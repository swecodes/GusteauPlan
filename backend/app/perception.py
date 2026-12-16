"""Perception: turn the user's text or grocery photo into structured fields. Each function = 1 LLM call."""
import base64

from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field

from .llm import structured_model, vision_model


class RecipeUser(BaseModel):
    available_groceries: list[str] = Field(default_factory=list, description="Ingredients that the user currently has, if mentioned.")
    preferred_cuisines: list[str] = Field(default_factory=list, description="Cuisine types the user prefers")
    food_preferences: list[str] = Field(default_factory=list, description="Dietary preferences such as vegetarian, vegan, gluten-free, low carb")
    max_cooking_time: int | None = Field(default=None, description="Maximum time in minutes the user is willing to spend while cooking this recipe")
    meal_type: str | None = Field(default=None, description="Type of meal the user wants, such as breakfast, lunch, dinner or snack")
    servings: int | None = Field(default=None, description="Number of people the recipe should serve")
    excluded_ingredients: list[str] = Field(default_factory=list, description="Ingredients the user wants to avoid while cooking")
    allergies: list[str] = Field(default_factory=list, description="Food allergies explicitly mentioned by the user")
    equipment_available: list[str] = Field(default_factory=list, description="Cooking equipment available to the user, if mentioned")
    planning_days: int | None = Field(default=None, description="Number of days the user wants to plan meals for")
    meals_per_day: int | None = Field(default=None, description="Number of meals per day the user wants planned")
    unclear_fields: list[str] = Field(default_factory=list, description="Fields whose values are uncertain and need clarification")


class PhotoUnavailable(Exception):
    """Raised when no vision-capable model can read the photo right now."""


def clean_text_input(raw_text: str) -> str:
    return " ".join(raw_text.split())


def filter_text_input(cleaned_text: str) -> str:
    if not any(char.isalnum() for char in cleaned_text):
        return ""
    return cleaned_text


async def perceive_text(raw_text: str) -> RecipeUser:
    text = filter_text_input(clean_text_input(raw_text))
    if not text:
        return RecipeUser()
    message = HumanMessage(content=f"""Extract only the recipe-related information from the user's message.
Only extract information that is explicitly stated. Do not invent groceries, allergies and preferences that are
not mentioned by the user. Leave unknown fields at their default states. Flag low-confidence extractions in unclear_fields.

User message: {text}""")
    return await structured_model(RecipeUser).ainvoke([message])


async def perceive_grocery_image(image_bytes: bytes, mime_type: str, context_note: str = "") -> RecipeUser:
    image_base64 = base64.b64encode(image_bytes).decode("utf-8")
    message = HumanMessage(content=[
        {"type": "text", "text": f"""Identify all the groceries and ingredients visible in this image. Extract only the
ingredients that can be reasonably identified. Do not infer allergies, dietary preferences, and quantities from the
image. Use the context note for additional user-provided details. Flag low-confidence extractions in unclear_fields.

Context note: {clean_text_input(context_note)}"""},
        {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{image_base64}"}},
    ])
    try:
        return await vision_model(RecipeUser).ainvoke([message])
    except Exception as e:
        raise PhotoUnavailable from e


class KeywordProposal(BaseModel):
    allergy: str
    keywords: list[str] = Field(description="Ingredient words that contain or often hide this allergen, lowercase, at most 12")


class KeywordProposals(BaseModel):
    proposals: list[KeywordProposal]


async def propose_keywords(allergies: list[str]) -> dict[str, list[str]]:
    """For allergies the dictionary doesn't know, propose ingredient keywords for the user to confirm."""
    result = await structured_model(KeywordProposals).ainvoke(
        f"For each food allergy below, list ingredient words a recipe might contain that include or hide it "
        f"(e.g. for mustard: mustard, dijon, mustard seed). Allergies: {', '.join(allergies)}")
    return {p.allergy.lower(): [k.strip().lower() for k in p.keywords][:12] for p in result.proposals}
