"""Demo 的單一記憶體內 session 狀態（design.md「狀態保存」）。

載入情境時整個重設（Notes 待確認 4：每次 Demo 結果相同）。
"""

from __future__ import annotations

from typing import Any, Optional

from app.models import RiskResult, Transfer
from app.sim_clock import SimClock

# 手機畫面代碼
SCREEN_FORM = "transfer_form"
SCREEN_SUCCESS = "success"
SCREEN_MEDIUM = "medium_card"
SCREEN_CANCELLED = "cancelled"
SCREEN_BLOCKED = "blocked"
SCREEN_DIALING = "dialing"
SCREEN_CONVERSATION = "conversation"
SCREEN_RECONFIRM = "reconfirm"  # 「我已確認，仍要轉帳」後的再確認畫面
SCREEN_DELAYED = "delayed"  # 延後中畫面
SCREEN_DELAY_CHECK = "delay_check"  # 24 小時後確認：「這段時間，對方有沒有再要你付其他費用？」
SCREEN_DELAY_YES = "delay_yes"  # 答「有」：這就是昨天猜到的下一步（或安撫訊息）
SCREEN_DELAY_NO = "delay_no"  # 答「沒有」：取消轉帳／仍要轉帳
SCREEN_DELAY_RECONFIRM = "delay_reconfirm"  # 答「沒有」→「仍要轉帳」後的再確認
SCREEN_AUTO_CANCELLED = "auto_cancelled"  # 48 小時自動取消
SCREEN_CARE_CALL = "care_call"  # 專員關懷電話的 App 內來電驗證畫面
SCREEN_RECHECK = "recheck"  # 中風險「幫我確認一下」：3 個問題
SCREEN_RECHECK_RESULT = "recheck_result"  # 重新評估的結果與下一步
SCREEN_HANDOFF = "handoff"  # 轉接反詐專員：等候與專員確認結果（轉帳保留，不延後）


class SessionState:
    def __init__(self) -> None:
        self.clock = SimClock()
        self.user_id: Optional[str] = None
        self.owner: Optional[str] = None
        self.scenario_id: Optional[str] = None
        self.to_account: str = ""
        self.amount: int = 0
        self.purpose: str = ""
        self.call_on: bool = False
        self.transfer: Optional[Transfer] = None
        self.risk: Optional[RiskResult] = None
        self.screen: str = SCREEN_FORM
        # 一分鐘對話引擎（app.conversation.ConversationEngine）；只在 HIGH 時建立
        self.conversation: Optional[Any] = None
        # 後台面板用（任務 13.1、14.5）：命中規則與權重、使用者最近一次的選擇、模型第二意見
        self.rule_hits: list[Any] = []
        self.last_choice: Optional[str] = None
        self.second_opinion: Optional[dict[str, Any]] = None
        # 中風險重新評估（app.recheck.Recheck）、評估前的原始結果、專員轉接、再確認畫面要返回哪裡
        self.recheck: Optional[Any] = None
        self.base_risk: Optional[RiskResult] = None
        self.handoff: Optional[dict[str, Any]] = None
        self.reconfirm_from: Optional[str] = None
        # 擋下時使用者通報收款人：{"channel": 對方在哪裡聯絡, "at": 模擬時間}
        self.report: Optional[dict[str, Any]] = None
        self._transfer_seq = 0

    def load_scenario(self, scn: dict) -> None:
        self.clock.set(scn["sim_time"])
        self.user_id = scn["user_id"]
        self.owner = scn.get("owner")
        self.scenario_id = scn["id"]
        self.to_account = scn["to_account"]
        self.amount = scn["amount"]
        self.purpose = scn["purpose"]
        self.call_on = scn["call_on"]
        self.transfer = None
        self.risk = None
        self.screen = SCREEN_FORM
        self.conversation = None
        self.rule_hits = []
        self.last_choice = None
        self.second_opinion = None
        self.reset_followups()

    def reset_followups(self) -> None:
        self.recheck = None
        self.base_risk = None
        self.handoff = None
        self.reconfirm_from = None
        self.report = None

    def next_transfer_id(self) -> str:
        self._transfer_seq += 1
        return f"T{self._transfer_seq:04d}"
