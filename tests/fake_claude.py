"""Scripted stand-in for the Messages API. Nothing leaves the machine."""

import itertools
from collections.abc import Awaitable, Callable
from typing import Any

from anthropic.types import Message

_ids = itertools.count(1)

Step = dict[str, Any] | Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | Exception


def _message(content: list[dict], stop_reason: str, model: str = "") -> dict[str, Any]:
    return {
        "id": f"msg_{next(_ids)}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "thinking", "thinking": "", "signature": "sig"}, *content],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1000, "output_tokens": 100},
    }


def says(text: str) -> dict[str, Any]:
    return _message([{"type": "text", "text": text}], "end_turn")


def calls(name: str, **arguments: Any) -> dict[str, Any]:
    block = {"type": "tool_use", "id": f"toolu_{next(_ids)}", "name": name, "input": arguments}
    return _message([block], "tool_use")


def refuses() -> dict[str, Any]:
    return _message([], "refusal")


class FakeClaude:
    def __init__(self) -> None:
        self.script: list[Step] = []
        self.requests: list[dict[str, Any]] = []

    def will(self, *steps: Step) -> None:
        self.script.extend(steps)

    async def create(self, **params: Any) -> Message:
        self.requests.append(params)
        if not self.script:
            raise AssertionError("Claude was called more times than the test expected")
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        if callable(step):
            step = await step(params)
        return Message.model_validate({**step, "model": params["model"]})

    def tool_results(self, request: int) -> list[dict[str, Any]]:
        last = self.requests[request]["messages"][-1]
        return [block for block in last["content"] if block.get("type") == "tool_result"]
