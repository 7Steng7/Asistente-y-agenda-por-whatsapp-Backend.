from typing import Literal

from pydantic import BaseModel


class MonthOut(BaseModel):
    month: str
    cost_usd: float
    budget_usd: float
    percent: int
    status: Literal["ok", "warning", "exhausted"]
    replies: int
    claude_input_tokens: int
    claude_output_tokens: int
    embedding_tokens: int


class UsageOut(BaseModel):
    current: MonthOut
    history: list[MonthOut]  # newest first, up to 12 months
