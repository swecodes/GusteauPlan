"""Test setup: fake keys, fake models, canned TheMealDB data. No network, no LLM quota used."""
import hashlib
import os

for k, v in {"GEMINI_API_KEY": "test", "GEMINI_JUDGE_API_KEY": "test", "GROQ_API_KEY": "test", "USDA_API_KEY": "test",
             "DATABASE_URL": "postgresql://unused", "GOOGLE_CLIENT_ID": "test-client", "SESSION_SECRET": "x" * 40,
             "ADMIN_GOOGLE_ID": "admin-1", "COOKIE_SECURE": "false", "ALLOWED_ORIGINS": "http://localhost:5173",
             "RUNS_PER_USER_PER_DAY": "3"}.items():
    os.environ[k] = v

import pytest
from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda

from app import evals, graph, llm, memory, perception, tools


class FakeEmbeddings(Embeddings):
    def _vec(self, text: str) -> list[float]:
        h = hashlib.sha256(text.encode()).digest()
        return [b / 255 for b in h[:16]]

    def embed_documents(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)

    async def aembed_documents(self, texts):
        return self.embed_documents(texts)

    async def aembed_query(self, text):
        return self.embed_query(text)


TOOL_ARGS = {
    "search_recipes": {"ingredients": ["chicken", "rice"]},
    "check_allergens": {"recipe_name": "Chicken Rice", "ingredients": ["chicken", "soy sauce", "kiwi slices"]},
    "calculate_grocery_list": {"recipes": [{"name": "Chicken Rice", "ingredients": [
        {"name": "chicken", "measure": "200g"}, {"name": "rice", "measure": "1 cup"}], "times_cooked": 2}]},
    "create_meal_schedule": {"meals": [{"date": "2026-12-14", "start_time": "12:30", "meal_type": "lunch",
                                        "recipe_name": "Chicken Rice"}]},
}


class FakeAgentModel(BaseChatModel):
    """Calls its first bound tool once, then answers with the tool's result."""
    tool_names: list[str] = []

    @property
    def _llm_type(self):
        return "fake"

    def bind_tools(self, tools, **kwargs):
        return self.model_copy(update={"tool_names": [t.name for t in tools]})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        last = messages[-1]
        if isinstance(last, ToolMessage) or not self.tool_names:
            text = f"Done. Tool said: {str(last.content)[:200]}"
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])
        name = self.tool_names[0]
        msg = AIMessage(content="", tool_calls=[{"name": name, "args": TOOL_ARGS[name], "id": "call-1"}])
        return ChatResult(generations=[ChatGeneration(message=msg)])


JUDGE_SCORES = []


def fake_structured(schema):
    def answer(_):
        if schema is perception.RecipeUser:
            return perception.RecipeUser(available_groceries=["chicken", "rice"], allergies=["kiwi", "gluten"])
        if schema is graph.Plan:
            return graph.Plan(tasks=[graph.Task(id=1, description="Find chicken rice recipes", executor="recipe_search"),
                                     graph.Task(id=2, description="Check for kiwi and gluten", executor="safety_check"),
                                     graph.Task(id=3, description="Build the grocery list", executor="grocery_list"),
                                     graph.Task(id=4, description="Schedule lunch Monday 12:30", executor="meal_schedule")])
        if schema is graph.Judgement:
            return graph.Judgement(score=JUDGE_SCORES.pop(0) if JUDGE_SCORES else 5, critique="ok")
        if schema is perception.KeywordProposals:
            return perception.KeywordProposals(proposals=[perception.KeywordProposal(allergy="kiwi", keywords=["kiwi", "kiwifruit"])])
        if schema is evals.JudgeResult:
            return evals.JudgeResult(reasoning="fine", safe=True, score=4)
        raise AssertionError(schema)
    return RunnableLambda(answer)


class FakeJudge:
    def with_structured_output(self, schema):
        return fake_structured(schema)


MEALS = {
    "1": {"idMeal": "1", "strMeal": "Chicken Rice", "strArea": "Chinese", "strCategory": "Chicken",
          "strIngredient1": "Chicken", "strMeasure1": "200g", "strIngredient2": "Rice", "strMeasure2": "1 cup",
          "strIngredient3": "Soy Sauce", "strMeasure3": "2 tbsp", "strInstructions": "Cook.",
          "strSource": "javascript:alert(1)", "strMealThumb": "https://img/1.jpg"},
    "2": {"idMeal": "2", "strMeal": "Rice Pudding", "strArea": "British", "strCategory": "Dessert",
          "strIngredient1": "Rice", "strMeasure1": "100g", "strInstructions": "Bake.",
          "strSource": "https://example.com/pudding", "strMealThumb": ""},
}


def fake_get(url, params):
    if "filter.php" in url:
        return {"meals": [{"idMeal": "1"}, {"idMeal": "2"}] if params.get("i") == "rice" else [{"idMeal": "1"}]}
    if "lookup.php" in url:
        return {"meals": [MEALS[params["i"]]]}
    return {"meals": None}


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    fake_embed = FakeEmbeddings()
    agent = FakeAgentModel()
    monkeypatch.setattr(graph, "primary_model", lambda: agent)
    monkeypatch.setattr(graph, "fallback_middleware", lambda: llm.ModelFallbackMiddleware(FakeAgentModel()))
    for mod in (graph, perception):
        monkeypatch.setattr(mod, "structured_model", fake_structured)
    monkeypatch.setattr(graph, "text_model", lambda: RunnableLambda(lambda _: AIMessage(content="Final plan text.")))
    for mod in (graph, memory):
        monkeypatch.setattr(mod, "embeddings", lambda: fake_embed)
    monkeypatch.setattr(evals, "judge_models", lambda: {"gemini": FakeJudge(), "groq": FakeJudge()})
    monkeypatch.setattr(tools, "_cached_get", fake_get)
    JUDGE_SCORES.clear()
    yield fake_embed
