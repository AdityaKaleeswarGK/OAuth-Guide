"""Talk to the AI model through OpenRouter. Tracks cost and obeys the spending limit."""

import asyncio
import os
from typing import TypeVar

from openai import APITimeoutError, AsyncOpenAI
from pydantic import BaseModel, ConfigDict, ValidationError

from . import keys
from .spend import SpendLimit

# What people can choose in the search bar. To offer another model, add a line.
MODELS = {
    "GPT-6 Luna": "openai/gpt-6-luna",
    "Gemini 2.5 Flash Lite": "google/gemini-2.5-flash-lite",
    "Qwen4 35B": "qwen/qwen4-35b-a3b",
    "DeepSeek V4.1 Flash": "deepseek/deepseek-v4.1-flash-1017",
}
DEFAULT_MODEL = MODELS["GPT-6 Luna"]

# How hard the AI thinks: (room for its thinking, in tokens; how many times longer we wait)
EFFORTS = {"low": (2_000, 1.0), "medium": (6_000, 1.5), "high": (16_000, 2.5)}

# Models that do not accept a temperature. They get a fixed seed instead.
USES_SEED = {"openai/gpt-6-luna"}

CALL_SECONDS = 60  # longest we wait for one reply, at low effort


def steady(model: str, variant: int = 0) -> dict:
    """Settings that make a model's answers more repeatable, though never identical. Another variant gives a different answer."""
    if model in USES_SEED:
        return {"seed": variant + 1}
    return {"temperature": 0} if variant == 0 and model in MODELS.values() else {}


def default_model() -> str:
    return os.getenv("MODEL") or DEFAULT_MODEL


def patience(effort: str) -> float:
    return EFFORTS[effort][1]


class Reply(BaseModel):
    """Base for the shapes the AI must reply in. Extra fields are not allowed."""

    model_config = ConfigDict(extra="forbid")


Shape = TypeVar("Shape", bound=Reply)


class BadReply(RuntimeError):
    """The AI did not reply in the shape we asked for."""


class Llm:
    def __init__(self, model: str | None = None, effort: str = "low"):
        self.model = model or default_model()
        self.effort = effort
        self.cost_usd = 0.0
        self.calls = 0
        self._spend = None if keys.visitor_pays() else SpendLimit()  # our limit is only for our own money
        self._client = AsyncOpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=keys.openrouter() or "missing",
            timeout=CALL_SECONDS * patience(effort),
            max_retries=1,
        )

    async def ask(self, shape: type[Shape], system: str, prompt: str, max_tokens: int = 4000, variant: int = 0) -> Shape:
        """Ask one question and get a checked reply. Tries twice if the reply is stuck or has the wrong shape.

        `variant` is for asking the same thing several times: each number gives its own answer.
        """
        for attempt in range(2):
            if self._spend:
                self._spend.assert_can_spend()
            try:
                # A stuck call can keep sending blanks, which fools the usual timeout, so we also time the whole call.
                async with asyncio.timeout(CALL_SECONDS * patience(self.effort)):
                    reply = await self._client.chat.completions.create(
                        model=self.model,
                        messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                        max_tokens=max_tokens + EFFORTS[self.effort][0],
                        **steady(self.model, variant + 10 * attempt),  # a retry must not repeat the same bad reply
                        response_format={
                            "type": "json_schema",
                            "json_schema": {"name": shape.__name__, "strict": True, "schema": shape.model_json_schema()},
                        },
                        extra_body={
                            "usage": {"include": True},
                            "reasoning": {"effort": self.effort},
                            "provider": {"require_parameters": True},  # only hosts that can keep to our reply shape
                        },
                    )
            except (TimeoutError, APITimeoutError):
                self._add_cost(0.002)  # we may still be charged for it
                continue
            self._track(reply.usage)
            text = (reply.choices[0].message.content or "") if reply.choices else ""
            try:
                return shape.model_validate_json(text)
            except ValidationError:
                continue
        raise BadReply("The AI model gave no usable reply twice")

    def _track(self, usage) -> None:
        cost = getattr(usage, "cost", None)
        if cost is None:  # no price reported, so assume a little above list price
            tokens_in, tokens_out = getattr(usage, "prompt_tokens", 0), getattr(usage, "completion_tokens", 0)
            cost = max(0.002, (tokens_in * 0.15 + tokens_out * 0.75) / 1e6)
        self._add_cost(cost)

    def _add_cost(self, cost: float) -> None:
        self.calls += 1
        self.cost_usd += cost
        if self._spend:
            self._spend.record(cost)
