"""Talk to the AI model through OpenRouter. Tracks cost and obeys the spending limit."""

import os
from typing import TypeVar

from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, ValidationError

from .spend import SpendLimit

DEFAULT_MODEL = "openai/gpt-6-luna"


class Reply(BaseModel):
    """Base for the shapes the AI must reply in. Extra fields are not allowed."""

    model_config = ConfigDict(extra="forbid")


Shape = TypeVar("Shape", bound=Reply)


class BadReply(RuntimeError):
    """The AI did not reply in the shape we asked for."""


class Llm:
    def __init__(self, model: str | None = None):
        self.model = model or os.getenv("MODEL") or DEFAULT_MODEL
        self.cost_usd = 0.0
        self.calls = 0
        self._spend = SpendLimit()
        self._client = AsyncOpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=os.getenv("OPENROUTER_API_KEY") or "missing",
            timeout=75,
            max_retries=1,
        )

    async def ask(self, shape: type[Shape], system: str, prompt: str, max_tokens: int = 4000) -> Shape:
        """Ask one question and get a checked reply. Tries twice if the reply has the wrong shape."""
        for _ in range(2):
            self._spend.assert_can_spend()
            reply = await self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                max_tokens=max_tokens,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": shape.__name__, "strict": True, "schema": shape.model_json_schema()},
                },
                extra_body={
                    "usage": {"include": True},
                    "reasoning": {"enabled": False} if self.model.startswith("google/") else {"effort": "low"},
                },
            )
            self._track(reply.usage)
            text = (reply.choices[0].message.content or "") if reply.choices else ""
            try:
                return shape.model_validate_json(text)
            except ValidationError:
                continue
        raise BadReply("The AI model gave an unusable reply twice")

    def _track(self, usage) -> None:
        cost = getattr(usage, "cost", None)
        if cost is None:  # no price reported, so assume a little above list price
            tokens_in, tokens_out = getattr(usage, "prompt_tokens", 0), getattr(usage, "completion_tokens", 0)
            cost = max(0.002, (tokens_in * 0.15 + tokens_out * 0.75) / 1e6)
        self.calls += 1
        self.cost_usd += cost
        self._spend.record(cost)
