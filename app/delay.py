"""延後管理器（任務 10.1；需求 15、16、17）。

狀態機（轉帳狀態 ∈ 已送出／已取消／延後中／已擋下）：

- delay()：狀態改為延後中；確認時間 = 目前模擬時間 + 24 小時，自動取消時間 = + 48 小時。
  已是延後中時維持原本的兩個時間；已擋下維持已擋下。
- call_165()：延後中維持延後中、不改期限；已擋下維持已擋下；尚未決定的轉帳（一分鐘對話、
  中風險提示卡）先 delay() 成延後中。
- check_due()：模擬時間到達確認時間時回傳提問「這段時間，對方有沒有再要你付其他費用？」。
- answer()：「有」／「沒有」與後續的取消、仍要轉帳、確認送出、返回。
- confirm_send()：只在答「沒有」→「仍要轉帳」→ 再確認之後才送出。
- tick_auto_cancel()：模擬時間到達自動取消時間且沒有最後決定時改為已取消；絕不自動送出。
- start_care_call()／record_care_call()：專員關懷電話；結果只接受三種，「已接通、確認是詐騙」
  維持延後中並設 agent_confirmed_scam。專員沒有任何送出轉帳的操作。
- request_handoff()：使用者在一分鐘對話按「轉接真人專員」（需求 25）。跟延後 24 小時一樣
  進入延後中（已是延後中時維持原本期限；已擋下不適用），並記下 AI 當下的詐騙類型、階段與
  猜測的下一步，讓後台延後中清單標示「使用者要求真人專員」。

時間只取自 SimClock。每次狀態變更（與被拒絕的操作）都寫一筆稽核。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from app.audit import AuditLogger
from app.models import (
    STATUS_BLOCKED,
    STATUS_CANCELLED,
    STATUS_DELAYED,
    STATUS_SENT,
    AuditEvent,
    DelayedTransfer,
    Transfer,
)
from app.sim_clock import SimClock

CONFIRM_AFTER = timedelta(hours=24)
AUTO_CANCEL_AFTER = timedelta(hours=48)

# --- 畫面文字 -------------------------------------------------------------------

CHECK_QUESTION = "這段時間，對方有沒有再要你付其他費用？"
GUESS_CONFIRMED_HEADLINE = "這就是昨天猜到的下一步"
# 答「有」但沒有猜測的下一步時，以安撫訊息取代上面那句（需求 17.10）
CALMING_TITLE = "先停下來，你做得很好"
CALMING_BODY = "對方又要你付錢時，先不要匯款。你可以取消這筆轉帳，或撥打 165 問問看。"
# 延後中畫面沒有猜測的下一步時的安撫訊息（需求 15.8）
DELAY_CALMING_MESSAGE = "先休息一下，不用急著決定。這段時間錢不會轉出，你隨時可以取消。"
AGENT_CONFIRMED_MESSAGE = "專員已確認這很可能是詐騙"
AUTO_CANCEL_MESSAGE = "延後 48 小時都沒有做最後決定，系統已自動取消這筆轉帳，錢沒有轉出。"
CARE_CALL_VERIFY_LINES = (
    "示範銀行反詐專員正在來電，這通電話是真的",
    "銀行不會要你轉帳或提供密碼",
)

# --- 關懷電話結果（只接受這三種，需求 16.3）---------------------------------------

CARE_CONFIRMED_SCAM = "已接通、確認是詐騙"
CARE_STILL_SEND = "已接通、使用者仍要轉帳"
CARE_NO_ANSWER = "未接通"
CARE_CALL_RESULTS: tuple[str, ...] = (CARE_CONFIRMED_SCAM, CARE_STILL_SEND, CARE_NO_ANSWER)

# --- 延後中的子階段 -------------------------------------------------------------

PHASE_WAITING = "waiting"  # 冷靜期，還沒到確認時間
PHASE_CHECK = "check"  # 已到確認時間，等使用者回答「有／沒有」
PHASE_YES = "answered_yes"  # 答「有」：主要按鈕取消、撥打 165
PHASE_NO = "answered_no"  # 答「沒有」：取消轉帳、仍要轉帳
PHASE_RECONFIRM = "reconfirm"  # 答「沒有」→「仍要轉帳」後的再確認
PHASE_DONE = "done"  # 已送出或已取消

ANSWER_YES = "有"
ANSWER_NO = "沒有"
CANCEL_WORDS = ("取消", "取消轉帳", "取消這筆轉帳")
STILL_SEND = "仍要轉帳"
CONFIRM_SEND = "確認送出"
GO_BACK = "返回"

SOURCE_DELAY = "延後24小時"
SOURCE_CALL_165 = "撥打165"
SOURCE_HANDOFF = "轉接真人專員"

# --- 轉接真人專員（需求 25）-------------------------------------------------------

HANDOFF_TAG = "使用者要求真人專員"
HANDOFF_TITLE = "正在為你轉接示範銀行反詐專員"
HANDOFF_BODY = "這筆轉帳已暫停，不會送出。"

_SEPARATORS = "、，, 　"


class DelayError(Exception):
    """延後流程拒絕這個操作（例如已是終態、尚未答「沒有」就想送出）。"""


def normalize_care_result(text: Any) -> Optional[str]:
    """把「已接通確認是詐騙」「已接通，確認是詐騙」等寫法對應回標準結果；不認得時回傳 None。"""
    key = "".join(ch for ch in str(text or "") if ch not in _SEPARATORS)
    for result in CARE_CALL_RESULTS:
        if "".join(ch for ch in result if ch not in _SEPARATORS) == key:
            return result
    return None


def _clean_guess(guess: Optional[str]) -> Optional[str]:
    text = (guess or "").strip()
    return text or None


def delayed_guess_message(guess: Optional[str]) -> str:
    """延後中畫面保留的猜測（需求 15.2）；沒有猜測時是安撫訊息（需求 15.8）。"""
    g = _clean_guess(guess)
    if not g:
        return DELAY_CALMING_MESSAGE
    g = g.rstrip("。！？!?.")
    return f"剛剛猜到的下一步：{g}。如果對方接下來真的這樣要求，就是我們剛剛說的情況。"


@dataclass
class DelayRecord:
    delayed: DelayedTransfer
    source: str
    delayed_at: datetime
    phase: str = PHASE_WAITING
    answer: Optional[str] = None
    agent_confirmed_scam: bool = False
    care_call_active: bool = False
    care_calls: list[dict[str, Any]] = field(default_factory=list)
    auto_cancelled: bool = False
    # 轉接真人專員（需求 25）：使用者主動要求時，記下 AI 當下整理的判斷給專員看
    handoff_requested: bool = False
    handoff_at: Optional[datetime] = None
    handoff_scam_type: Optional[str] = None
    handoff_stage: Optional[str] = None
    handoff_guess: Optional[str] = None

    @property
    def handoff_pending(self) -> bool:
        """使用者要求真人專員、專員還沒打過關懷電話（手機停在轉接畫面）。"""
        return (
            self.handoff_requested
            and self.phase == PHASE_WAITING
            and not self.care_call_active
            and not self.care_calls
        )

    def handoff_payload(self) -> Optional[dict[str, Any]]:
        if not self.handoff_requested:
            return None
        return {
            "tag": HANDOFF_TAG,
            "requested_at": self.handoff_at.isoformat() if self.handoff_at else None,
            "scam_type": self.handoff_scam_type or "不確定",
            "stage": self.handoff_stage or "無",
            "guessed_next_step": self.handoff_guess or "無",
            "pending": self.handoff_pending,
        }

    @property
    def transfer(self) -> Transfer:
        return self.delayed.transfer

    @property
    def is_open(self) -> bool:
        return self.transfer.status == STATUS_DELAYED

    def answer_yes_text(self) -> tuple[str, str]:
        """答「有」之後的（標題, 內文）。"""
        guess = _clean_guess(self.delayed.guessed_next_step)
        if guess:
            return GUESS_CONFIRMED_HEADLINE, f"昨天猜到的是：{guess.rstrip('。！？!?.')}。"
        return CALMING_TITLE, CALMING_BODY

    def to_payload(self) -> dict[str, Any]:
        d = self.delayed
        t = self.transfer
        guess = _clean_guess(d.guessed_next_step)
        yes_title, yes_body = self.answer_yes_text()
        return {
            "transfer_id": t.transfer_id,
            "from_account": t.from_account,
            "to_account": t.to_account,
            "amount": t.amount,
            "purpose": t.purpose,
            "status": t.status,
            "source": self.source,
            "reasons": list(d.reasons),
            "scam_type": d.scam_type,
            "guessed_next_step": guess or "無",
            "has_guess": guess is not None,
            "delayed_at": self.delayed_at.isoformat(),
            "confirm_time": d.confirm_time.isoformat(),
            "auto_cancel_time": d.auto_cancel_time.isoformat(),
            "phase": self.phase,
            "answer": self.answer,
            "agent_confirmed_scam": self.agent_confirmed_scam,
            "care_call_active": self.care_call_active,
            "care_calls": [dict(c) for c in self.care_calls],
            "auto_cancelled": self.auto_cancelled,
            "delayed_message": delayed_guess_message(guess),
            "agent_message": AGENT_CONFIRMED_MESSAGE if self.agent_confirmed_scam else None,
            "check_question": CHECK_QUESTION,
            "yes_title": yes_title,
            "yes_body": yes_body,
            "auto_cancel_message": AUTO_CANCEL_MESSAGE if self.auto_cancelled else None,
            "handoff_requested": self.handoff_requested,
            "handoff_label": HANDOFF_TAG if self.handoff_requested else None,
            "handoff": self.handoff_payload(),
            "handoff_title": HANDOFF_TITLE,
            "handoff_body": HANDOFF_BODY,
        }


ContextProvider = Callable[[], dict[str, Any]]

_AUDIT_FIELD_NAMES = set(AuditEvent.__dataclass_fields__)


class DelayManager:
    def __init__(
        self,
        clock: SimClock,
        audit: Optional[AuditLogger] = None,
        context: Optional[ContextProvider] = None,
    ) -> None:
        self.clock = clock
        self.audit = audit
        # 稽核補充欄位（例如風險等級、對話輪數、LLM 判斷），由 API 層提供
        self.context = context
        self.records: dict[str, DelayRecord] = {}

    # -- 查詢 ---------------------------------------------------------------

    def reset(self) -> None:
        self.records.clear()

    def get(self, transfer_id: Optional[str]) -> Optional[DelayRecord]:
        if transfer_id is None:
            return None
        return self.records.get(transfer_id)

    def open_records(self) -> list[DelayRecord]:
        return [r for r in self.records.values() if r.is_open]

    # -- 稽核 ---------------------------------------------------------------

    def _transfer_payload(self, transfer: Transfer, rec: Optional[DelayRecord]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "transfer_id": transfer.transfer_id,
            "from_account": transfer.from_account,
            "to_account": transfer.to_account,
            "amount": transfer.amount,
            "purpose": transfer.purpose,
            "status": transfer.status,
        }
        if rec is not None:
            payload["confirm_time"] = rec.delayed.confirm_time.isoformat()
            payload["auto_cancel_time"] = rec.delayed.auto_cancel_time.isoformat()
        return payload

    def _log(self, event_type: str, transfer: Transfer, **fields: Any) -> None:
        if self.audit is None:
            return
        data: dict[str, Any] = {}
        if self.context is not None:
            try:
                data.update(self.context() or {})
            except Exception:  # 補充欄位失敗不影響流程
                data = {}
        data.update(fields)
        data = {k: v for k, v in data.items() if k in _AUDIT_FIELD_NAMES}
        data.pop("event_type", None)
        data.pop("transfer", None)
        rec = self.records.get(transfer.transfer_id)
        self.audit.write(
            AuditEvent(
                event_type=event_type,
                transfer=self._transfer_payload(transfer, rec),
                **data,
            )
        )

    def _reject(self, transfer: Transfer, op: str, message: str) -> DelayError:
        self._log("rejected", transfer, user_choice=op)
        return DelayError(message)

    def _require_open(self, transfer: Transfer, op: str) -> DelayRecord:
        rec = self.records.get(transfer.transfer_id)
        if rec is None or transfer.status != STATUS_DELAYED:
            status = transfer.status or "尚未決定"
            raise self._reject(transfer, op, f"這筆轉帳目前不是延後中（{status}），無法{op}")
        return rec

    # -- 進入延後 -----------------------------------------------------------

    def delay(
        self,
        transfer: Transfer,
        reasons: Optional[list[str]] = None,
        scam_type: Optional[str] = None,
        guessed_next_step: Optional[str] = None,
        source: str = SOURCE_DELAY,
    ) -> Optional[DelayRecord]:
        """把轉帳設為延後中（需求 15.1）。已擋下回傳 None 且維持已擋下。"""
        if transfer.status == STATUS_BLOCKED:
            return None
        rec = self.records.get(transfer.transfer_id)
        if transfer.status == STATUS_DELAYED and rec is not None:
            return rec  # 已是延後中：維持原本的確認時間與自動取消時間
        if transfer.status in (STATUS_SENT, STATUS_CANCELLED):
            raise self._reject(transfer, source, f"這筆轉帳已經{transfer.status}，無法延後")

        now = self.clock.now()
        delayed = DelayedTransfer(
            transfer=transfer,
            confirm_time=now + CONFIRM_AFTER,
            auto_cancel_time=now + AUTO_CANCEL_AFTER,
            reasons=list(reasons or []),
            scam_type=scam_type or "不確定",
            guessed_next_step=_clean_guess(guessed_next_step),
        )
        transfer.status = STATUS_DELAYED
        rec = DelayRecord(delayed=delayed, source=source, delayed_at=now)
        self.records[transfer.transfer_id] = rec
        self._log("delay", transfer, user_choice=source, reasons=list(delayed.reasons))
        return rec

    def call_165(
        self,
        transfer: Transfer,
        reasons: Optional[list[str]] = None,
        scam_type: Optional[str] = None,
        guessed_next_step: Optional[str] = None,
    ) -> str:
        """按「撥打 165」後的狀態只會是延後中或已擋下（需求 15.9、15.10）。

        尚未決定的轉帳先延後；延後中與已擋下維持原狀態並記錄一筆稽核；
        已送出／已取消也維持原狀態（只記錄撥打）。回傳按下後的轉帳狀態。
        """
        if transfer.status == "":
            self.delay(transfer, reasons, scam_type, guessed_next_step, source=SOURCE_CALL_165)
            return transfer.status
        self._log("call_165", transfer, user_choice=SOURCE_CALL_165)
        return transfer.status

    # -- 轉接真人專員（需求 25）----------------------------------------------

    def request_handoff(
        self,
        transfer: Transfer,
        reasons: Optional[list[str]] = None,
        scam_type: Optional[str] = None,
        guessed_next_step: Optional[str] = None,
        stage: Optional[str] = None,
    ) -> DelayRecord:
        """使用者要求真人專員：跟延後 24 小時一樣進入延後中，絕不送出。

        尚未決定的轉帳 → delay()（確認時間 +24 小時、自動取消時間 +48 小時）；
        已是延後中 → 維持原本的兩個時間；已擋下、已送出、已取消 → 拒絕（DelayError）。
        記下 AI 當下的詐騙類型、階段與猜測的下一步，並寫一筆 handoff_request 稽核。
        """
        if transfer.status == STATUS_BLOCKED:
            raise self._reject(transfer, SOURCE_HANDOFF, "這筆轉帳已被擋下，不適用轉接真人專員")
        rec = self.delay(transfer, reasons, scam_type, guessed_next_step, source=SOURCE_HANDOFF)
        if rec is None:  # pragma: no cover - 已擋下在上面就拒絕了
            raise DelayError("這筆轉帳已被擋下，不適用轉接真人專員")
        rec.handoff_requested = True
        rec.handoff_at = self.clock.now()
        rec.handoff_scam_type = scam_type or "不確定"
        rec.handoff_stage = (stage or "").strip() or None
        rec.handoff_guess = _clean_guess(guessed_next_step)
        self._log("handoff_request", transfer, user_choice=SOURCE_HANDOFF)
        return rec

    # -- 使用者取消 ---------------------------------------------------------

    def cancel(self, transfer: Transfer, choice: str = "取消") -> str:
        rec = self._require_open(transfer, choice)
        transfer.status = STATUS_CANCELLED
        rec.phase = PHASE_DONE
        rec.care_call_active = False
        self._log("cancel", transfer, user_choice=choice)
        return transfer.status

    # -- 24 小時後確認 ------------------------------------------------------

    def check_due(self, transfer: Transfer) -> Optional[str]:
        """模擬時間到達確認時間（且未到自動取消時間）時回傳確認提問（需求 17.1）。"""
        rec = self.records.get(transfer.transfer_id)
        if rec is None or not rec.is_open:
            return None
        now = self.clock.now()
        if now >= rec.delayed.auto_cancel_time or now < rec.delayed.confirm_time:
            return None
        if rec.phase == PHASE_WAITING:
            rec.phase = PHASE_CHECK
        if rec.phase == PHASE_CHECK:
            return CHECK_QUESTION
        return None

    def answer(self, transfer: Transfer, answer: str) -> str:
        """24 小時後確認畫面的回答或選擇（需求 17.2–17.5、17.7）。回傳之後的轉帳狀態。"""
        a = "".join(str(answer or "").split())
        rec = self._require_open(transfer, a or "回答")
        if a in CANCEL_WORDS:
            return self.cancel(transfer, a)
        if rec.phase == PHASE_CHECK and a in (ANSWER_YES, ANSWER_NO):
            rec.answer = a
            rec.phase = PHASE_YES if a == ANSWER_YES else PHASE_NO
            self._log("fast_forward_answer", transfer, user_choice=a)
            return transfer.status
        if rec.phase == PHASE_NO and a == STILL_SEND:
            rec.phase = PHASE_RECONFIRM
            self._log("fast_forward_answer", transfer, user_choice=a)
            return transfer.status
        if rec.phase == PHASE_RECONFIRM and a == CONFIRM_SEND:
            return self.confirm_send(transfer)
        if rec.phase == PHASE_RECONFIRM and a == GO_BACK:
            rec.phase = PHASE_NO
            self._log("fast_forward_answer", transfer, user_choice=a)
            return transfer.status
        raise self._reject(transfer, a or "回答", "目前這個畫面不能這樣選擇")

    def confirm_send(self, transfer: Transfer) -> str:
        """只在答「沒有」→「仍要轉帳」→ 再確認之後才送出（需求 15.6、17.5）。"""
        rec = self._require_open(transfer, CONFIRM_SEND)
        if rec.phase != PHASE_RECONFIRM:
            raise self._reject(
                transfer,
                CONFIRM_SEND,
                "要先在 24 小時後確認畫面回答「沒有」並選擇「仍要轉帳」，再確認一次才會送出",
            )
        transfer.status = STATUS_SENT
        rec.phase = PHASE_DONE
        rec.care_call_active = False
        self._log("send", transfer, user_choice=CONFIRM_SEND)
        return transfer.status

    # -- 48 小時自動取消 ----------------------------------------------------

    def tick_auto_cancel(self) -> list[str]:
        """模擬時間到達自動取消時間、仍未做最後決定的延後中轉帳改為已取消（需求 17.6、17.8）。"""
        now = self.clock.now()
        cancelled: list[str] = []
        for tid, rec in self.records.items():
            if rec.is_open and now >= rec.delayed.auto_cancel_time:
                rec.transfer.status = STATUS_CANCELLED
                rec.phase = PHASE_DONE
                rec.auto_cancelled = True
                rec.care_call_active = False
                self._log("auto_cancel", rec.transfer, user_choice="48 小時未決定，自動取消")
                cancelled.append(tid)
        return cancelled

    # -- 專員關懷電話 -------------------------------------------------------

    def start_care_call(self, transfer: Transfer) -> DelayRecord:
        rec = self._require_open(transfer, "撥打關懷電話")
        rec.care_call_active = True
        self._log("care_call_start", transfer, user_choice="撥打關懷電話")
        return rec

    def record_care_call(self, transfer: Transfer, result: str) -> DelayRecord:
        """記錄通話結果（只接受三種）。不會改變轉帳狀態，也不會送出轉帳（需求 16.4、16.7）。"""
        canonical = normalize_care_result(result)
        if canonical is None:
            raise ValueError("通話結果只能是：" + "／".join(CARE_CALL_RESULTS))
        rec = self._require_open(transfer, "記錄關懷電話結果")
        rec.care_call_active = False
        rec.care_calls.append({"sim_time": self.clock.now().isoformat(), "result": canonical})
        if canonical == CARE_CONFIRMED_SCAM:
            rec.agent_confirmed_scam = True
        self._log("care_call", transfer, care_call_result=canonical)
        return rec
