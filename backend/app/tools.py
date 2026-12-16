"""MCP tool server: recipe search, grocery math, allergen check, nutrition, meal schedule.

Only two outside hosts are ever called: TheMealDB and USDA FoodData Central.
Error messages never include request URLs, so API keys can't leak into LLM context.
"""
import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from fractions import Fraction
from typing import Annotated
from urllib.parse import urlencode, urlparse

import requests
from mcp.server import MCPServer
from pydantic import BaseModel, Field

from .config import get_settings

REQUEST_TIMEOUT_SECONDS = 10
MAX_INSTRUCTION_CHARS = 1000
MAX_LOOKUPS = 8  # caps outside calls per tool call
CACHE_TTL_SECONDS = 24 * 3600
USDA_URL = "https://api.nal.usda.gov/fdc/v1/foods/search"

_cache: dict[tuple, tuple[float, list | dict]] = {}


def _cached_get(url: str, params: dict) -> list | dict:
    """GET with a 1-day in-memory cache, so repeated searches don't hit the API again."""
    key = (url, tuple(sorted(params.items())))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL_SECONDS:
        return hit[1]
    response = requests.get(url, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()
    data = response.json()
    _cache[key] = (time.time(), data)
    return data


# ---------- Recipe search (TheMealDB) ----------

def _mealdb_get(endpoint: str, params: dict) -> list[dict]:
    url = f"https://www.themealdb.com/api/json/v1/{get_settings().mealdb_api_key}/{endpoint}"
    meals = _cached_get(url, params).get("meals")
    return meals if isinstance(meals, list) else []


def _meal_ids(filter_key: str, value: str) -> set[str]:
    return {meal["idMeal"] for meal in _mealdb_get("filter.php", {filter_key: value})}


def _safe_link(url: str | None, meal_id: str) -> str:
    """Only pass on plain http(s) links; anything else falls back to TheMealDB's own page."""
    parsed = urlparse(url or "")
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return url
    return f"https://www.themealdb.com/meal/{meal_id}"


def _format_recipe(meal: dict, matched: int) -> dict:
    ingredients = []
    for i in range(1, 21):
        name = (meal.get(f"strIngredient{i}") or "").strip()
        if name:
            measure = (meal.get(f"strMeasure{i}") or "").strip()
            ingredients.append({"name": name.lower(), "measure": measure})
    return {
        "id": meal["idMeal"],
        "name": meal.get("strMeal"),
        "cuisine": meal.get("strArea"),
        "category": meal.get("strCategory"),
        "matched_user_ingredients": matched,
        "ingredients": ingredients,
        "instructions": (meal.get("strInstructions") or "")[:MAX_INSTRUCTION_CHARS],
        "source": _safe_link(meal.get("strSource"), meal["idMeal"]),
        "image": _safe_link(meal.get("strMealThumb"), meal["idMeal"]),
    }


def search_recipes(
    ingredients: Annotated[list[str], Field(description="Specific ingredients the user has, e.g. 'chicken', 'spinach', 'rice'.")] = [],
    cuisine: Annotated[str | None, Field(description="Optional cuisine such as 'Italian', 'Mexican', 'Japanese'.")] = None,
    category: Annotated[str | None, Field(description="Optional category like 'Breakfast', 'Vegan', 'Seafood'.")] = None,
    max_results: Annotated[int, Field(ge=1, le=10, description="Maximum number of recipes to return.")] = 5,
    dish_name: Annotated[str | None, Field(description="Exact dish name to look up, e.g. 'chicken handi'. Use instead of ingredients when the user names a dish.")] = None,
) -> dict:
    """Search TheMealDB for real recipes that use the user's available ingredients.
    Recipes are ranked by how many of the user's ingredients they use and can be narrowed by cuisine and category.
    Use this before building a meal plan. Ingredients must be specific. Call this once per request."""
    if dish_name:
        try:
            meals = _mealdb_get("search.php", {"s": dish_name.strip()})
        except requests.RequestException:
            return {"error": "The recipe service is unreachable right now. Do not suggest recipes from memory."}
        if not meals:
            return {"recipes": [], "message": f"'{dish_name}' was not found in the recipe database. Do not invent it."}
        return {"recipes": [_format_recipe(m, 0) for m in meals[:max_results]]}

    if not ingredients:
        return {"error": "No ingredients given. Ask the user which specific ingredients they have."}

    ingredients = ingredients[:MAX_LOOKUPS]
    failed_lookups = []
    match_counts = Counter()
    for ingredient in ingredients:
        query = ingredient.strip().lower().replace(" ", "_")
        try:
            match_counts.update(_meal_ids("i", query))
        except requests.RequestException:
            failed_lookups.append(f"ingredient '{ingredient}'")
    if len(failed_lookups) == len(ingredients):
        return {"error": "The recipe service (TheMealDB) is unreachable right now. "
                         "Tell the user it is unavailable and do not suggest recipes from memory."}

    for filter_key, value in (("a", cuisine), ("c", category)):
        if not value:
            continue
        try:
            allowed = _meal_ids(filter_key, value.strip().title())
            match_counts = Counter({mid: n for mid, n in match_counts.items() if mid in allowed})
        except requests.RequestException:
            failed_lookups.append(f"filter '{value}'")

    if not match_counts:
        return {"recipes": [],
                "message": "No recipes match these ingredients. Ask the user for more ingredients or looser filters; do not search again",
                "failed_lookups": failed_lookups}

    recipes = []
    for meal_id, matched in match_counts.most_common(max_results):
        try:
            meals = _mealdb_get("lookup.php", {"i": meal_id})
        except requests.RequestException:
            failed_lookups.append(f"recipe {meal_id}")
            continue
        if meals:
            recipes.append(_format_recipe(meals[0], matched))
    return {"recipes": recipes, "failed_lookups": failed_lookups}


# ---------- Grocery list ----------

UNIT_CONVERSIONS = {"g": ("g", 1), "kg": ("g", 1000), "oz": ("g", 28.35), "lb": ("g", 453.6), "lbs": ("g", 453.6),
                    "ml": ("ml", 1), "l": ("ml", 1000), "tsp": ("ml", 4.93), "tbsp": ("ml", 14.79), "tbs": ("ml", 14.79),
                    "cup": ("ml", 236.6), "cups": ("ml", 236.6)}
MEASURE_PATTERN = re.compile(r"^(\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)\s*([a-z]+)?")


class IngredientLine(BaseModel):
    name: str = Field(description="Ingredient name, example: 'spinach'.")
    measure: str = Field(default="", description="Quantity text such as '200g'")


class PlannedRecipe(BaseModel):
    name: str = Field(description="Recipe name")
    ingredients: list[IngredientLine] = Field(description="Ingredients with measures.")
    times_cooked: float = Field(default=1, gt=0, description="How many times this recipe is made in the meal plan")


def _parse_measure(measure: str) -> tuple[float, str] | None:
    match = MEASURE_PATTERN.match(measure.lower().strip())
    if not match:
        return None
    try:
        amount = float(sum(Fraction(part) for part in match.group(1).split()))
    except (ValueError, ZeroDivisionError):
        return None
    unit = match.group(2) or ""
    if unit in UNIT_CONVERSIONS:
        base_unit, factor = UNIT_CONVERSIONS[unit]
        return amount * factor, base_unit
    return amount, "count"


def calculate_grocery_list(
    recipes: Annotated[list[PlannedRecipe], Field(description="Recipes chosen for the meal plan.")],
    available_groceries: Annotated[list[str], Field(description="Ingredients the user already has.")] = [],
) -> dict:
    """Calculate the grocery list for a meal plan. Multiplies each recipe's quantities by how many times it is
    cooked, adds them up across recipes, and leaves out what the user already has. Use after the plan is chosen."""
    owned = [item.strip().lower() for item in available_groceries]
    totals = defaultdict(float)
    check_pantry = set()
    for recipe in recipes:
        recipe = PlannedRecipe.model_validate(recipe)
        for line in recipe.ingredients:
            name = line.name.strip().lower()
            if any(_contains_word(name, item) for item in owned):
                continue
            parsed = _parse_measure(line.measure)
            if parsed is None:
                check_pantry.add(name)
                continue
            amount, unit = parsed
            totals[(name, unit)] += amount * recipe.times_cooked
    grocery_list = [{"item": name, "quantity": round(amount, 1), "unit": unit}
                    for (name, unit), amount in sorted(totals.items())]
    return {"grocery_list": grocery_list, "check_pantry": sorted(check_pantry)}


# ---------- Allergen check ----------

ALLERGENS = {
    "dairy": ["milk", "butter", "cheese", "cream", "yogurt", "ghee", "parmesan", "mozzarella"],
    "egg": ["egg", "mayonnaise"],
    "fish": ["fish", "salmon", "tuna", "cod", "anchovy"],
    "shellfish": ["shrimp", "prawn", "crab", "lobster"],
    "nut": ["almond", "walnut", "cashew", "pecan", "pistachio", "hazelnut", "pesto", "pine nut"],
    "peanut": ["peanut"],
    "gluten": ["flour", "wheat", "bread", "pasta", "spaghetti", "noodle", "soy sauce"],
    "soy": ["soy", "tofu", "miso"],
    "sesame": ["sesame", "tahini"],
    # EU extras
    "celery": ["celery", "celeriac"],
    "mustard": ["mustard", "dijon"],
    "lupin": ["lupin", "lupine"],
    "sulphites": ["sulphite", "sulfite", "wine", "dried apricot"],
    "molluscs": ["clam", "mussel", "oyster", "scallop", "squid", "octopus", "calamari", "snail"],
}
ALIASES = {"milk": "dairy", "lactose": "dairy", "eggs": "egg", "tree nut": "nut", "tree nuts": "nut", "nuts": "nut",
           "peanuts": "peanut", "wheat": "gluten", "celiac": "gluten", "coeliac": "gluten", "crustacean": "shellfish",
           "crustaceans": "shellfish", "soya": "soy", "sulfites": "sulphites", "sulphite": "sulphites",
           "sulfite": "sulphites", "mollusc": "molluscs", "mollusk": "molluscs", "mollusks": "molluscs"}
BUILT_IN = set(ALLERGENS) | set(ALIASES)


def _canonical(allergy: str) -> str:
    a = allergy.strip().lower()
    return ALIASES.get(a, a)


def _contains_word(text: str, keyword: str) -> bool:
    """Whole-word match: 'egg' matches 'eggs' but not 'eggplant'."""
    return re.search(rf"\b{re.escape(keyword)}s?\b", text) is not None


def check_allergens(
    recipe_name: Annotated[str, Field(description="Name of the recipe being checked")],
    ingredients: Annotated[list[str], Field(description="Ingredient names from the recipe.")],
    allergies: Annotated[list[str], Field(description="User allergies, e.g. dairy, egg, fish, shellfish, nut, peanut, gluten, soy, sesame, celery, mustard, lupin, sulphites, molluscs")] = [],
    excluded_ingredients: Annotated[list[str], Field(description="Ingredients the user will not eat, like mushrooms")] = [],
    custom_allergens: Annotated[dict[str, list[str]], Field(description="Confirmed keyword lists for allergies not built in. Filled by the backend.")] = {},
) -> dict:
    """Check a recipe's ingredients against the user's allergies and excluded ingredients, including hidden
    allergen sources. Run this on every recipe before adding it to the meal plan, and drop any recipe where 'safe' is false."""
    rules = {}
    for a in allergies:
        name = _canonical(a)
        rules[f"allergy:{name}"] = ALLERGENS.get(name) or custom_allergens.get(name) or [name]
    for name, keywords in custom_allergens.items():
        rules.setdefault(f"allergy:{name}", keywords)
    rules.update({f"excluded:{e.strip().lower()}": [e.strip().lower()] for e in excluded_ingredients})
    conflicts = []
    for ingredient in ingredients:
        text = ingredient.lower()
        for reason, keywords in rules.items():
            if any(_contains_word(text, kw.lower()) for kw in keywords):
                conflicts.append(f"{ingredient} ({reason})")
    return {"recipe": recipe_name, "safe": not conflicts, "conflicts": conflicts}


# ---------- Nutrition (USDA) ----------

NUTRIENTS = {"Energy": "calories_kcal", "Protein": "protein_g", "Carbohydrate, by difference": "carbs_g",
             "Total lipid (fat)": "fat_g"}


def get_nutrition(
    ingredients: Annotated[list[str], Field(description="Ingredients named precisely, e.g. 'spinach raw', 'chickpeas cooked'.")],
) -> dict:
    """Look up calories, protein, carbs and fat per 100g for each ingredient from the USDA FoodData Central database."""
    key = get_settings().usda_api_key.get_secret_value()
    results, failed = {}, []
    for ingredient in ingredients[:MAX_LOOKUPS]:
        try:
            foods = _cached_get(USDA_URL, {"query": ingredient, "pageSize": 1, "dataType": "SR Legacy",
                                           "api_key": key}).get("foods", [])
        except requests.RequestException:
            failed.append(f"{ingredient}: lookup failed")
            continue
        if not foods:
            failed.append(f"{ingredient}: not found")
            continue
        values = {NUTRIENTS[n["nutrientName"]]: n.get("value") for n in foods[0].get("foodNutrients", [])
                  if n.get("nutrientName") in NUTRIENTS and (n["nutrientName"] != "Energy" or n.get("unitName") == "KCAL")}
        results[ingredient] = {"matched_food": foods[0].get("description"), "per_100g": values}
    return {"nutrition": results, "failed_lookups": failed}


# ---------- Meal schedule (Google Calendar links; .ics is built by the API) ----------

class ScheduledMeal(BaseModel):
    date: str = Field(description="Date of the meal, YYYY-MM-DD")
    start_time: str = Field(description="Start time, 24 hour HH:MM")
    duration_minutes: int = Field(default=30, gt=0, le=240, description="Length of the meal slot in minutes")
    meal_type: str = Field(description="breakfast, lunch, dinner or snack")
    recipe_name: str = Field(description="Name of the recipe")
    recipe_link: str = Field(default="", description="Link to the recipe if known")
    groceries: list[str] = Field(default_factory=list, description="Groceries needed for this meal")


def create_meal_schedule(
    meals: Annotated[list[ScheduledMeal], Field(description="Meals to schedule, using only the dates and times the user gave.")],
) -> dict:
    """Create one calendar event per meal with the recipe link and groceries. The user adds each event to Google
    Calendar with one click or downloads all of them as a calendar file. Use only the dates, meals and times the user gave."""
    if not meals:
        return {"error": "No meals given. Ask the user which days, meals and times to schedule."}
    events = []
    for meal in meals[:21]:
        meal = ScheduledMeal.model_validate(meal)
        try:
            start = datetime.strptime(f"{meal.date} {meal.start_time}", "%Y-%m-%d %H:%M")
        except ValueError:
            return {"error": f"Bad date or time for {meal.recipe_name}: use YYYY-MM-DD and HH:MM"}
        end = start + timedelta(minutes=meal.duration_minutes)
        title = f"{meal.meal_type.title()}: {meal.recipe_name}"
        link = meal.recipe_link if urlparse(meal.recipe_link).scheme in ("http", "https") else ""
        details = f"Recipe: {link or 'n/a'}\nGroceries: {', '.join(meal.groceries) or 'none'}"
        dates = f"{start:%Y%m%dT%H%M%S}/{end:%Y%m%dT%H%M%S}"
        events.append({
            "title": title, "start": start.isoformat(), "end": end.isoformat(), "details": details,
            "google_calendar_url": "https://calendar.google.com/calendar/render?"
                                   + urlencode({"action": "TEMPLATE", "text": title, "dates": dates, "details": details}),
        })
    return {"events": events}


def _ics_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def build_ics(events: list[dict], stamp: str) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Gusteau Plan//EN"]
    for i, e in enumerate(events):
        start, end = datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"])
        lines += ["BEGIN:VEVENT", f"UID:{stamp}-{i}@gusteauplan", f"DTSTAMP:{stamp}",
                  f"DTSTART:{start:%Y%m%dT%H%M%S}", f"DTEND:{end:%Y%m%dT%H%M%S}",
                  f"SUMMARY:{_ics_text(e['title'])}", f"DESCRIPTION:{_ics_text(e['details'])}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


# ---------- MCP server ----------

recipe_server = MCPServer("recipe-tools", log_level="WARNING")
for fn in (search_recipes, calculate_grocery_list, check_allergens, get_nutrition, create_meal_schedule):
    recipe_server.tool(name=fn.__name__)(fn)
