"""資料模型與共用常數（design.md「Data Models」）。

所有與使用者可見行為相關的時間都來自 SimClock，不在這裡呼叫真實時鐘。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

# 詐騙類型清單（劇本庫、LLM 輸出、後台面板共用同一組名稱）
SCAM_TYPES: list[str] = [
    "假投資",
    "假交友投資",
    "假檢警",
    "解除分期",
    "網購",
    "不確定",
]

# 風險等級
LEVELS: list[str] = ["LOW", "MEDIUM", "HIGH", "BLOCK"]

# 轉帳狀態
STATUS_SENT = "已送出"
STATUS_CANCELLED = "已取消"
STATUS_DELAYED = "延後中"
STATUS_BLOCKED = "已擋下"
STATUSES: list[str] = [STATUS_SENT, STATUS_CANCELLED, STATUS_DELAYED, STATUS_BLOCKED]


@dataclass
class ScoringContext:
    """風險評分器的輸入。只帶入評分需要的事實，不做 I/O、不讀真實時鐘。"""

    is_first_payee: bool = False
    designated_added_days_ago: Optional[int] = None
    designated_count_7d: int = 0
    median_90d: int = 0
    balance: int = 0
    amount: int = 0
    purpose: str = ""
    payee_opened_days_ago: Optional[int] = None
    distinct_senders_24h: int = 0
    is_watchlisted: bool = False
    sim_time: Optional[datetime] = None
    call_on: bool = False


@dataclass
class RiskResult:
    """風險評分器的輸出（需求 7）。"""

    score: int
    level: str
    reasons: list[str] = field(default_factory=list)
    hit_rules: list[str] = field(default_factory=list)


@dataclass
class Transfer:
    transfer_id: str
    from_account: str
    to_account: str
    amount: int
    purpose: str
    status: str


@dataclass
class DelayedTransfer:
    transfer: Transfer
    confirm_time: datetime
    auto_cancel_time: datetime
    reasons: list[str] = field(default_factory=list)
    scam_type: str = "不確定"
    guessed_next_step: Optional[str] = None


@dataclass
class LLMAnalysis:
    reply: str
    scam_type: str
    stage: str
    guessed_next_step: str
    red_flags: list[str] = field(default_factory=list)
    confidence: float = 0.0


@dataclass
class SecondOpinion:
    score: int
    level: str
    top_features: list[tuple[str, float]] = field(default_factory=list)
    needs_manual_review: bool = False


@dataclass
class AuditEvent:
    """稽核事件（需求 20）。欄位皆可為 None，依事件類型填入需要的欄位。"""

    sim_time: Optional[str] = None
    event_type: str = ""
    transfer: Optional[dict[str, Any]] = None
    score: Optional[int] = None
    level: Optional[str] = None
    reasons: Optional[list[str]] = None
    entered_conversation: Optional[bool] = None
    conversation_rounds: Optional[int] = None
    llm_analysis: Optional[dict[str, Any]] = None
    is_fallback: Optional[bool] = None
    user_choice: Optional[str] = None
    matched_line_ids: Optional[list[str]] = None
    care_call_result: Optional[str] = None
