"""FastAPI 後端（任務 5.1、7.13、9.2）。

- A、C、D：評分後分流（LOW 放行、MEDIUM 提示卡、BLOCK 擋下）。
- B（HIGH）：建立 ConversationEngine，回傳固定模板開場（不呼叫 LLM）；
  POST /api/conversation/reply 執行一輪對話；decision 支援取消、再確認送出與返回。
- 延後 24 小時、撥打 165、快轉 24 小時、24 小時後確認、48 小時自動取消與專員關懷電話
  由 DelayManager 處理（任務 10.3）。
- POST /api/conversation/paste：貼上對方訊息，本機比對 165 LINE ID（任務 12.8）。
- GET /api/state 的 back_office：銀行後台面板的固定結構（任務 13.1）；模型第二意見只顯示、
  不改變風險等級（任務 14.5）。
- 稽核（任務 15.1）：評分、擋下、送出、取消與延後流程的每一步都帶齊需求 20.2 的欄位
  （分數、等級、理由、是否進入對話、對話輪數、LLM 判斷、是否備援、使用者選擇）；
  165 只記命中的 ID，不保存使用者輸入或貼上的原文。

- 轉接真人專員（任務 20；需求 25）：decision action「轉接真人專員」或 POST /api/conversation/handoff，
  轉帳進入延後中（同延後 24 小時，不會送出），後台延後中清單標示「使用者要求真人專員」。
  一分鐘對話，以及中風險「幫我確認一下」的結果畫面都可以轉接。
- 中風險「幫我確認一下」：POST /api/recheck/start、/api/recheck/answer，3 題後依固定規則重新評估。
- 擋下後通報收款人：POST /api/block/report（只供後台顯示，不改變警示名單）。
- 營運 KPI 與收款端人頭帳戶偵測：GET /api/state 的 back_office.kpi、back_office.mule（只供後台顯示）；
  POST /api/backoffice/kpi/reset 清掉統計。
- 三個網址（任務 21）：/ 桌面 Demo、/phone 手機版、/backoffice 銀行後台；共用同一個 session。
- 分享密碼（任務 21）：環境變數 DEMO_PASSWORD 非空時，所有路徑都要 HTTP Basic 驗證
  （使用者名稱不限，用 secrets.compare_digest 比對密碼）；未設定時不驗證。密碼絕不印出或寫入稽核。

LLM 用戶端工廠：LLM_BACKEND 未設定或不是 bedrock 時一律用 Mock；
bedrock 時用 ResilientLLMClient 包住 BedrockLLMClient，整個 app 共用一個實例（共用 1.2 秒節流）。
稽核檔路徑、資料目錄與 LLM 用戶端都可注入，測試用暫存目錄與 Mock。
"""

from __future__ import annotations

import base64
import binascii
import os
import secrets
from datetime import timedelta
from typing import Any, Callable, Mapping, Optional

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.audit import AuditLogger
from app.bedrock_client import BEDROCK_REGION, BedrockLLMClient, ResilientLLMClient
from app.conversation import (
    ConversationClosedError,
    ConversationEngine,
    PasteRejectedError,
)
from app.data_store import DataStore
from app.delay import (
    CARE_CALL_RESULTS,
    CARE_CALL_VERIFY_LINES,
    CARE_CONFIRMED_SCAM,
    CARE_NO_ANSWER,
    CARE_STILL_SEND,
    PHASE_CHECK,
    PHASE_NO,
    PHASE_RECONFIRM,
    PHASE_YES,
    SOURCE_HANDOFF,
    DelayError,
    DelayManager,
    DelayRecord,
    normalize_care_result,
)
from app.block_guide import ALREADY_PAID_TEXT, NEW_ACCOUNT_WARNING, REPORT_CHANNELS, WHY_TEXT, pick_guide
from app.kpi import KpiEntry, compute_kpis
from app.line_id import LineIdMatcher, build_line_matcher
from app.llm_client import LLMClient, MockBedrockClient
from app.models import (
    STATUS_BLOCKED,
    STATUS_CANCELLED,
    STATUS_DELAYED,
    STATUS_SENT,
    AuditEvent,
    Transfer,
)
from app.mule_detector import evaluate_payee, rank_payees
from app.playbook import PlaybookLoader
from app.risk_scorer import (
    LEVEL_LABELS,
    RULE_NAMES,
    WATCHLIST_REASON,
    WATCHLIST_RULE,
    RiskScorer,
)
from app.scenarios import SCENARIOS
from app.second_opinion import SecondOpinionModel, second_opinion_payload, unavailable_payload
from app.session import (
    SCREEN_AUTO_CANCELLED,
    SCREEN_BLOCKED,
    SCREEN_CANCELLED,
    SCREEN_CARE_CALL,
    SCREEN_CONVERSATION,
    SCREEN_DELAY_CHECK,
    SCREEN_DELAY_NO,
    SCREEN_DELAY_RECONFIRM,
    SCREEN_DELAY_YES,
    SCREEN_DELAYED,
    SCREEN_DIALING,
    SCREEN_HANDOFF,
    SCREEN_MEDIUM,
    SCREEN_RECHECK,
    SCREEN_RECHECK_RESULT,
    SCREEN_RECONFIRM,
    SCREEN_SUCCESS,
    SessionState,
)
from app.recheck import Recheck

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")

MAX_REPLY_CHARS = 500
MAX_PASTE_CHARS = 1000

# 轉接真人專員的關懷電話結果 → 營運 KPI 的專員結果代碼（app.kpi.AGENT_LABELS）
KPI_AGENT_RESULTS = {
    CARE_CONFIRMED_SCAM: "scam",
    CARE_STILL_SEND: "still_send",
    CARE_NO_ANSWER: "no_answer",
}

LLMFactory = Callable[[], LLMClient]

_PHASE_SCREENS = {
    PHASE_CHECK: SCREEN_DELAY_CHECK,
    PHASE_YES: SCREEN_DELAY_YES,
    PHASE_NO: SCREEN_DELAY_NO,
    PHASE_RECONFIRM: SCREEN_DELAY_RECONFIRM,
}


def _safe_print(text: str) -> None:
    try:
        print(text)
    except UnicodeEncodeError:  # 終端機編碼不支援中文時改印 ASCII，啟動不中斷
        print(text.encode("ascii", "replace").decode("ascii"))


def build_llm_factory(env: Optional[Mapping[str, str]] = None) -> tuple[LLMFactory, str]:
    """依 LLM_BACKEND 建立 LLM 用戶端工廠，回傳（工廠, 啟動時要印出的說明）。

    - mock（或未設定、其他值）：每場對話一個新的 MockBedrockClient.demo_script_b()，
      讓每次 Demo 的對話從第 1 輪腳本開始。
    - bedrock：整個 app 共用同一個 ResilientLLMClient（使用者回覆與貼上訊息共用節流）。
    說明文字不含任何金鑰。
    """
    env = os.environ if env is None else env
    backend = str(env.get("LLM_BACKEND", "") or "mock").strip().lower()
    if backend == "bedrock":
        bedrock = BedrockLLMClient(env=env)
        shared = ResilientLLMClient(bedrock.analyze)
        state = "已設定" if bedrock.is_configured() else "未設定"
        label = f"LLM：Bedrock（{BEDROCK_REGION}，模型 ID {state}）"
        return (lambda: shared), label
    return MockBedrockClient.demo_script_b, "LLM：Mock"


def _norm_action(action: str) -> str:
    return action.replace(" ", "").replace("\u3000", "")


INDEX_HTML = os.path.join(STATIC_DIR, "index.html")
AUTH_REALM_HEADER = 'Basic realm="demo", charset="UTF-8"'


def basic_auth_ok(header: Optional[str], expected_password: bytes) -> bool:
    """HTTP Basic 驗證：使用者名稱不限，只用 secrets.compare_digest 比對密碼。"""
    if not header:
        return False
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "basic" or not token.strip():
        return False
    try:
        decoded = base64.b64decode(token.strip(), validate=True)
    except (binascii.Error, ValueError):
        return False
    _, sep, password = decoded.partition(b":")
    if not sep:
        return False
    return secrets.compare_digest(password, expected_password)


def create_app(
    audit_path: Optional[str] = None,
    data_dir: str = "data",
    llm_client: Optional[LLMClient] = None,
    llm_factory: Optional[LLMFactory] = None,
    line_matcher: Optional[LineIdMatcher] = None,
    second_opinion_model: Optional[SecondOpinionModel] = None,
    demo_password: Optional[str] = None,
) -> FastAPI:
    app = FastAPI(title="轉帳前詐騙守門員")

    # 分享密碼：DEMO_PASSWORD 非空時，每個路徑都要 HTTP Basic 驗證；未設定時不驗證。
    # 密碼只留在記憶體裡比對，不印出、不寫進稽核或回應。
    password = os.environ.get("DEMO_PASSWORD", "") if demo_password is None else demo_password
    if password:
        expected_password = password.encode("utf-8")

        @app.middleware("http")
        async def _require_demo_password(request: Request, call_next: Callable[..., Any]) -> Any:
            if basic_auth_ok(request.headers.get("authorization"), expected_password):
                return await call_next(request)
            return PlainTextResponse(
                "需要密碼才能開啟這個 Demo",
                status_code=401,
                headers={"WWW-Authenticate": AUTH_REALM_HEADER},
            )

        _safe_print("Demo 密碼保護：已啟用（HTTP Basic，使用者名稱不限）")
    else:
        _safe_print("Demo 密碼保護：未啟用（DEMO_PASSWORD 未設定）")

    session = SessionState()
    store = DataStore(data_dir)
    scorer = RiskScorer()
    playbook = PlaybookLoader().load(os.path.join(data_dir, "scam_playbook.json"))
    logger = AuditLogger(
        audit_path or os.environ.get("AUDIT_PATH", "logs/audit.jsonl"),
        clock=session.clock,
    )

    if llm_client is not None:
        injected = llm_client
        factory: LLMFactory = lambda: injected
        llm_label = f"LLM：注入的用戶端（{type(llm_client).__name__}）"
    elif llm_factory is not None:
        factory = llm_factory
        llm_label = "LLM：注入的用戶端工廠"
    else:
        factory, llm_label = build_llm_factory()
    _safe_print(llm_label)

    # 165 LINE ID 名單：只在本機比對（真實名單存在時與 Demo 假名單合併）
    if line_matcher is not None:
        matcher = line_matcher
        matcher_label = "165 名單：注入的比對器"
    else:
        matcher, matcher_label = build_line_matcher(data_dir)
    _safe_print(matcher_label)

    # 模型第二意見：模型檔不存在或無法載入時是「模型未載入」狀態，流程照常（需求 19.4）
    model = second_opinion_model if second_opinion_model is not None else SecondOpinionModel()
    _safe_print(model.label())

    app.state.session = session
    app.state.second_opinion = model
    app.state.store = store
    app.state.scorer = scorer
    app.state.audit = logger
    app.state.playbook = playbook
    app.state.llm_factory = factory
    app.state.llm_label = llm_label
    app.state.line_matcher = matcher
    app.state.line_matcher_label = matcher_label

    def _delay_audit_context() -> dict[str, Any]:
        """延後流程稽核的補充欄位：需求 20.2 的評估欄位（不含使用者原文）。"""
        return _evaluation_fields()

    delays = DelayManager(session.clock, logger, context=_delay_audit_context)
    app.state.delays = delays

    # 營運 KPI：記錄這次執行評估過的每筆轉帳（物件參照，狀態改變時 KPI 跟著更新）。
    # 情境按鈕不會清掉 KPI；只有後台「重設統計」或重啟後端才會清掉。
    kpi_history: list[dict[str, Any]] = []
    # 延後紀錄在載入情境或開始新轉帳時會被清掉；清掉前先留一份給 KPI 用
    delay_archive: dict[str, DelayRecord] = {}
    app.state.kpi_history = kpi_history
    # 載入情境後發起的轉帳與發起時的模擬時間；App 首頁用它扣餘額、列最近交易（只供顯示）
    app_transfers: list[tuple[Transfer, str]] = []
    # 擋下時使用者對收款帳戶的通報（帳號 → 通報紀錄）；只供後台顯示，不改變人頭帳戶分數與警示名單。
    # 跟 KPI 一樣，情境按鈕不會清掉，「重設統計」才會清掉。
    payee_reports: dict[str, list[dict[str, Any]]] = {}

    def _reset_delays() -> None:
        delay_archive.update(delays.records)
        delays.reset()

    def _risk_payload() -> Optional[dict[str, Any]]:
        if session.risk is None:
            return None
        return {
            "score": session.risk.score,
            "level": session.risk.level,
            "reasons": session.risk.reasons,
            "hit_rules": session.risk.hit_rules,
        }

    def _transfer_payload() -> Optional[dict[str, Any]]:
        if session.transfer is None:
            return None
        t = session.transfer
        return {
            "transfer_id": t.transfer_id,
            "from_account": t.from_account,
            "to_account": t.to_account,
            "amount": t.amount,
            "purpose": t.purpose,
            "status": t.status,
        }

    def _conversation_payload() -> Optional[dict[str, Any]]:
        if session.conversation is None:
            return None
        return session.conversation.to_payload()

    def _current_delay() -> Optional[DelayRecord]:
        t = session.transfer
        return delays.get(t.transfer_id) if t is not None else None

    def _delay_payload() -> Optional[dict[str, Any]]:
        rec = _current_delay()
        return rec.to_payload() if rec is not None else None

    def _delay_screen(rec: Optional[DelayRecord]) -> str:
        """延後中的轉帳依子階段對應的手機畫面。"""
        if rec is None:
            return SCREEN_DELAYED
        if rec.handoff_pending:
            # 使用者要求真人專員、專員還沒來電：停在轉接畫面（需求 25.3）
            return SCREEN_HANDOFF
        return _PHASE_SCREENS.get(rec.phase, SCREEN_DELAYED)

    def _paste_state() -> dict[str, Any]:
        conv = session.conversation
        if conv is None:
            return {"hits_165": [], "paste_count": 0, "paste_disabled": True, "paste_disabled_reason": None}
        return {
            "hits_165": [dict(h, line_ids=list(h["line_ids"])) for h in conv.hits_165],
            "paste_count": conv.paste_count,
            "paste_disabled": conv.paste_disabled,
            "paste_disabled_reason": conv.paste_disabled_reason,
        }

    def _app_payload() -> Optional[dict[str, Any]]:
        """手機 App 首頁、帳戶總覽與收款人選單要用的帳戶資料（合成資料，只供顯示）。"""
        if session.user_id is None:
            return None
        acc = store.accounts.get(session.user_id)
        if acc is None:
            return None
        nicknames = {
            d["account_id"]: d.get("nickname") or d["account_id"]
            for d in acc.get("designated_accounts", [])
        }
        history = sorted(
            (t for t in store.transactions if t.get("from_account") == session.user_id),
            key=lambda t: str(t.get("sim_time", "")),
            reverse=True,
        )
        # 這次 Demo 中已送出的轉帳（新的在前）；延後、取消、攔截的不扣餘額
        sent_now = [
            {
                "to_account": t.to_account,
                "amount": t.amount,
                "sim_time": sim_time,
                "purpose": t.purpose,
            }
            for t, sim_time in reversed(app_transfers)
            if t.status == STATUS_SENT and t.from_account == session.user_id
        ]
        frequent: list[dict[str, Any]] = []
        for t in history:
            if t["to_account"] not in {f["account_id"] for f in frequent}:
                frequent.append(
                    {"account_id": t["to_account"], "nickname": nicknames.get(t["to_account"], t["to_account"])}
                )
        return {
            "owner": acc.get("owner"),
            "account_no": acc.get("account_no", ""),
            "balance": acc.get("balance", 0) - sum(t["amount"] for t in sent_now),
            "designated": [
                {
                    "account_id": d["account_id"],
                    "nickname": nicknames[d["account_id"]],
                    "added_days_ago": d.get("added_days_ago"),
                }
                for d in acc.get("designated_accounts", [])
            ],
            "frequent": frequent,
            "sent": sent_now,
            "recent": [
                {
                    "to_account": t["to_account"],
                    "nickname": nicknames.get(t["to_account"], t["to_account"]),
                    "amount": t.get("amount", 0),
                    "sim_time": t.get("sim_time"),
                    "purpose": t.get("purpose", ""),
                }
                for t in (sent_now + history)[:5]
            ],
        }

    def _base_risk_payload() -> Optional[dict[str, Any]]:
        """重新評估過時，評估前的原始結果（後台顯示「35 → 90 分」用）。"""
        b = session.base_risk
        if b is None:
            return None
        return {"score": b.score, "level": b.level, "reasons": list(b.reasons)}

    def _block_payload() -> Optional[dict[str, Any]]:
        """擋下畫面：錢還在、為什麼不能轉、對方接下來可能怎麼說、可以先確認什麼、通報。"""
        t = session.transfer
        risk = session.risk
        if t is None or t.status != STATUS_BLOCKED or risk is None:
            return None
        guide = pick_guide(t.purpose)
        return {
            "amount": t.amount,
            "why": WHY_TEXT,
            "other_reasons": [r for r in risk.reasons if r != WATCHLIST_REASON],
            "topic": guide.topic,
            "next_moves": list(guide.next_moves),
            "new_account_warning": NEW_ACCOUNT_WARNING,
            "checks_title": guide.checks_title,
            "checks": list(guide.checks),
            "already_paid": ALREADY_PAID_TEXT,
            "report_channels": list(REPORT_CHANNELS),
            "report": session.report,
        }

    def _state_payload() -> dict[str, Any]:
        return {
            "app": _app_payload(),
            **_paste_state(),
            "delay": _delay_payload(),
            "delayed_list": [r.to_payload() for r in delays.open_records()],
            "care_call_results": list(CARE_CALL_RESULTS),
            "care_call_verify_lines": list(CARE_CALL_VERIFY_LINES),
            "line_id_list": matcher_label,
            "scenario_id": session.scenario_id,
            "user_id": session.user_id,
            "owner": session.owner,
            "sim_time": session.clock.now().isoformat(),
            "call_on": session.call_on,
            "form": {
                "to_account": session.to_account,
                "amount": session.amount,
                "purpose": session.purpose,
            },
            "screen": session.screen,
            "risk": _risk_payload(),
            "base_risk": _base_risk_payload(),
            "transfer": _transfer_payload(),
            "conversation": _conversation_payload(),
            "recheck": session.recheck.to_payload() if session.recheck is not None else None,
            "block": _block_payload(),
            "llm_backend": llm_label,
            "second_opinion": session.second_opinion,
            "second_opinion_label": model.label(),
            "back_office": _back_office_payload(),
        }

    def _level() -> Optional[str]:
        return session.risk.level if session.risk is not None else None

    def _last_analysis() -> Any:
        """本場對話最近一次有效的分析結果（回覆或貼上）；沒有時為 None。"""
        conv = session.conversation
        if conv is None:
            return None
        for entry in reversed(conv.timeline):
            if getattr(entry, "analysis", None) is not None:
                return entry.analysis
        return None

    def _any_fallback() -> bool:
        conv = session.conversation
        if conv is None:
            return False
        return any(bool(getattr(e, "is_fallback", False)) for e in conv.timeline)

    def _conversation_snapshot() -> Optional[dict[str, Any]]:
        """稽核用：目前對話的判斷（不含使用者原文）。"""
        conv = session.conversation
        if conv is None:
            return None
        last = _last_analysis()
        return {
            "scam_type": conv.current_scam_type,
            "stage": conv.current_stage,
            "guessed_next_step": conv.guessed_next_step,
            "red_flags": list(last.red_flags) if last is not None else [],
            "confidence": last.confidence if last is not None else None,
        }

    def _rounds() -> Optional[int]:
        return session.conversation.rounds if session.conversation is not None else None

    def _evaluation_fields() -> dict[str, Any]:
        """需求 20.2：每筆轉帳評估稽核事件的共同欄位（使用者選擇由各事件自己帶）。"""
        risk = session.risk
        conv = session.conversation
        return {
            "score": risk.score if risk is not None else None,
            "level": risk.level if risk is not None else None,
            "reasons": list(risk.reasons) if risk is not None else None,
            "entered_conversation": conv is not None,
            "conversation_rounds": conv.rounds if conv is not None else 0,
            "llm_analysis": _conversation_snapshot(),
            "is_fallback": _any_fallback(),
        }

    # -- 銀行後台面板（任務 13.1）-------------------------------------------

    def _rule_rows() -> list[dict[str, Any]]:
        """命中規則：代碼、中文名稱、權重與對應理由（依貢獻由高到低）。"""
        risk = session.risk
        if risk is None:
            return []
        rows: list[dict[str, Any]] = []
        reasons = list(risk.reasons)
        offset = 0
        if risk.level == "BLOCK" and reasons and reasons[0] == WATCHLIST_REASON:
            rows.append(
                {
                    "code": WATCHLIST_RULE,
                    "name": RULE_NAMES[WATCHLIST_RULE],
                    "weight": None,
                    "reason": WATCHLIST_REASON,
                }
            )
            offset = 1
        weights = {h.code: h.weight for h in session.rule_hits}
        for i, code in enumerate(risk.hit_rules):
            j = i + offset
            rows.append(
                {
                    "code": code,
                    "name": RULE_NAMES.get(code, code),
                    "weight": weights.get(code),
                    "reason": reasons[j] if j < len(reasons) else "",
                }
            )
        return rows

    def _analysis_rows() -> list[dict[str, Any]]:
        """每輪分析（對話輪次與貼上訊息依時間順序），沒有猜測時為「無」。"""
        conv = session.conversation
        if conv is None:
            return []
        rows: list[dict[str, Any]] = []
        for entry in conv.to_payload()["entries"]:
            a = entry.get("analysis")
            is_paste = entry.get("kind") == "paste"
            rows.append(
                {
                    "kind": entry.get("kind"),
                    "label": (
                        f"貼上第 {entry.get('paste_no')} 則（不計輪次）"
                        if is_paste
                        else f"第 {entry.get('round')} 輪"
                    ),
                    "round": entry.get("round"),
                    "paste_no": entry.get("paste_no"),
                    "scam_type": a["scam_type"] if a else None,
                    "stage": a["stage"] if a else None,
                    "guessed_next_step": entry.get("guessed_next_step") or "無",
                    "red_flags": list(a["red_flags"]) if a else [],
                    "confidence": a["confidence"] if a else None,
                    "is_fallback": bool(entry.get("is_fallback")),
                    "fallback_label": "備援回覆" if entry.get("is_fallback") else None,
                    "hit_165": bool(entry.get("hit_165")) if is_paste else False,
                    "matched_line_ids": list(entry.get("matched_line_ids") or []) if is_paste else [],
                }
            )
        return rows

    def _final_decision() -> dict[str, Any]:
        t = session.transfer
        status = t.status if t is not None and t.status else None
        return {
            "choice": session.last_choice,
            "choice_label": session.last_choice or ("尚未決定" if t is not None else "—"),
            "status": status,
            "status_label": status or ("尚未決定" if t is not None else "—"),
        }

    def _care_call_log() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for rec in delays.records.values():
            for c in rec.care_calls:
                out.append({"transfer_id": rec.transfer.transfer_id, **c})
        return out

    # -- 收款端人頭帳戶偵測、營運 KPI（只供後台顯示，不改變風險等級與流程）----------

    def _mule_payload() -> dict[str, Any]:
        ranked = rank_payees(store.payee_profiles(), store.watchlist)
        current_id = session.transfer.to_account if session.transfer is not None else None

        def with_reports(p: dict[str, Any]) -> dict[str, Any]:
            # 使用者通報只是附註：不加分、不改等級
            reps = payee_reports.get(p["account_id"], [])
            return {**p, "reports": len(reps), "report_channels": [r["channel"] for r in reps]}

        current: Optional[dict[str, Any]] = None
        if current_id is not None:
            profile = store.payees.get(current_id)
            if profile is not None:
                current = with_reports(
                    evaluate_payee(profile, is_watchlisted=current_id in store.watchlist).to_payload()
                )
        return {
            "accounts": [with_reports(r.to_payload()) for r in ranked],
            "reports_total": sum(len(v) for v in payee_reports.values()),
            "current_account": current_id,
            "current": current,
            "needs_review_count": sum(1 for r in ranked if r.needs_review),
            "watch_count": sum(1 for r in ranked if r.level == "MEDIUM" and not r.is_watchlisted),
        }

    def _kpi_entries() -> list[KpiEntry]:
        entries: list[KpiEntry] = []
        for h in kpi_history:
            t: Transfer = h["transfer"]
            conv = h["conversation"]
            rec = delays.get(t.transfer_id) or delay_archive.get(t.transfer_id)
            timeline = list(conv.timeline) if conv is not None else []
            entries.append(
                KpiEntry(
                    amount=t.amount,
                    level=h["risk"].level,
                    status=t.status,
                    entered_conversation=conv is not None,
                    rounds=conv.rounds if conv is not None else 0,
                    llm_calls=len(timeline),
                    fallback_calls=sum(1 for e in timeline if getattr(e, "is_fallback", False)),
                    hits_165=len(conv.hits_165) if conv is not None else 0,
                    delayed=rec is not None,
                    auto_cancelled=bool(rec.auto_cancelled) if rec is not None else False,
                    care_calls=len(rec.care_calls) if rec is not None else 0,
                    recheck=h["followup"]["recheck"],
                    handoffs=h["followup"]["handoffs"],
                    agent_results=tuple(h["followup"]["results"]),
                    ref=t.transfer_id,
                    sim_time=h["sim_time"],
                    owner=h["owner"],
                    to_account=t.to_account,
                    score=h["risk"].score,
                    recheck_scores=h["followup"]["recheck_scores"],
                    reported=h["followup"]["reported"],
                )
            )
        return entries

    def _kpi_followup(transfer: Optional[Transfer] = None) -> Optional[dict[str, Any]]:
        """這筆轉帳（預設是目前這筆）在 KPI 紀錄裡的後續處理（重新評估、專員轉接）；重設統計後可能找不到。"""
        target = session.transfer if transfer is None else transfer
        for h in reversed(kpi_history):
            if h["transfer"] is target:
                return h["followup"]
        return None

    def _kpi_payload(mule: dict[str, Any]) -> dict[str, Any]:
        out = compute_kpis(_kpi_entries())
        out["mule"] = {
            "needs_review": mule["needs_review_count"],
            "watch": mule["watch_count"],
            "reports": mule["reports_total"],
        }
        return out

    def _back_office_payload() -> dict[str, Any]:
        risk = session.risk
        conv = session.conversation
        mule = _mule_payload()
        risk_block: Optional[dict[str, Any]] = None
        if risk is not None:
            risk_block = {
                "score": risk.score,
                "level": risk.level,
                "level_label": LEVEL_LABELS.get(risk.level, risk.level),
                "hit_rules": list(risk.hit_rules),
                "rules": _rule_rows(),
                "reasons": list(risk.reasons),
                "reason_count": len(risk.reasons),
            }
        analysis_block: dict[str, Any] = {
            "entered": conv is not None,
            "rounds": conv.rounds if conv is not None else 0,
            "max_rounds": conv.max_rounds if conv is not None else None,
            "current_scam_type": conv.current_scam_type if conv is not None else None,
            "current_stage": (conv.current_stage or None) if conv is not None else None,
            "guessed_next_step": (conv.guessed_next_step or "無") if conv is not None else None,
            "any_fallback": _any_fallback(),
            "turns": _analysis_rows(),
        }
        hits = _paste_state()["hits_165"]
        return {
            "risk": risk_block,
            "analysis": analysis_block,
            "hits_165": hits,
            "red_flags_165": [
                f"貼上的 LINE ID 已被 165 通報過：{'、'.join(h['line_ids'])}" for h in hits
            ],
            "final_decision": _final_decision(),
            "delayed_list": [r.to_payload() for r in delays.open_records()],
            "care_calls": _care_call_log(),
            "second_opinion": session.second_opinion,
            "base_risk": _base_risk_payload(),
            "recheck": session.recheck.to_payload() if session.recheck is not None else None,
            "mule": mule,
            "kpi": _kpi_payload(mule),
        }

    def _require_pending_transfer(allow_delayed: bool = False) -> Transfer:
        t = session.transfer
        if t is None:
            raise HTTPException(status_code=400, detail="目前沒有待處理的轉帳")
        if t.status == STATUS_BLOCKED:
            raise HTTPException(status_code=409, detail="這筆轉帳已被擋下，無法送出")
        if t.status in (STATUS_SENT, STATUS_CANCELLED):
            raise HTTPException(status_code=409, detail=f"這筆轉帳已經{t.status}")
        if t.status == STATUS_DELAYED and not allow_delayed:
            # 延後中的轉帳只能在 24 小時後確認畫面明確確認後送出（需求 15.6）
            raise HTTPException(
                status_code=409, detail="這筆轉帳延後中，要在 24 小時後確認畫面確認後才能送出"
            )
        return t

    def _delay_call(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except DelayError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    def _require_open_delay() -> tuple[Transfer, DelayRecord]:
        t = session.transfer
        rec = _current_delay()
        if t is None or rec is None or t.status != STATUS_DELAYED:
            raise HTTPException(status_code=409, detail="目前沒有延後中的轉帳")
        return t, rec

    def _delay_inputs() -> dict[str, Any]:
        """進入延後時要保留的理由、詐騙類型與猜測的下一步。"""
        conv = session.conversation
        return {
            "reasons": list(session.risk.reasons) if session.risk is not None else [],
            "scam_type": conv.current_scam_type if conv is not None else "不確定",
            "guessed_next_step": conv.guessed_next_step if conv is not None else None,
        }

    def _request_handoff() -> DelayRecord:
        """「轉接真人專員」（需求 25）：同延後 24 小時進入延後中，絕不送出；已擋下不適用。

        尚未決定的轉帳只能從一分鐘對話，或中風險「幫我確認一下」的結果畫面轉接。
        """
        t = session.transfer
        if t is None:
            raise HTTPException(status_code=400, detail="目前沒有待處理的轉帳")
        if t.status == STATUS_BLOCKED:
            raise HTTPException(status_code=409, detail="這筆轉帳已被擋下，不適用轉接真人專員")
        if t.status in (STATUS_SENT, STATUS_CANCELLED):
            raise HTTPException(status_code=409, detail=f"這筆轉帳已經{t.status}")
        in_conversation = (
            _level() == "HIGH" and session.conversation is not None and session.screen == SCREEN_CONVERSATION
        )
        in_recheck_result = session.screen == SCREEN_RECHECK_RESULT and _level() in ("MEDIUM", "HIGH")
        if t.status == "" and not (in_conversation or in_recheck_result):
            raise HTTPException(status_code=409, detail="目前不在一分鐘對話中")
        conv = session.conversation
        stage = (conv.current_stage or None) if conv is not None else None
        rec = _delay_call(lambda: delays.request_handoff(t, stage=stage, **_delay_inputs()))
        session.screen = _delay_screen(rec)
        session.last_choice = SOURCE_HANDOFF
        fu = _kpi_followup()
        if fu is not None:
            fu["handoffs"] += 1
        return rec

    def _delay_response(extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        out = {
            "screen": session.screen,
            "sim_time": session.clock.now().isoformat(),
            "transfer": _transfer_payload(),
            "delay": _delay_payload(),
        }
        if extra:
            out.update(extra)
        return out

    @app.post("/api/scenario/{scenario_id}")
    def load_scenario(scenario_id: str) -> dict[str, Any]:
        scn = SCENARIOS.get(scenario_id.upper())
        if scn is None:
            raise HTTPException(status_code=404, detail="找不到這個情境")
        session.load_scenario(scn)
        _reset_delays()  # Notes 待確認 4：載入情境時清掉延後中清單
        app_transfers.clear()
        return _state_payload()

    @app.post("/api/demo/call-toggle")
    def call_toggle(body: Optional[dict] = Body(default=None)) -> dict[str, Any]:
        if body is not None and "call_on" in body:
            session.call_on = bool(body["call_on"])
        else:
            session.call_on = not session.call_on
        return {"call_on": session.call_on}

    @app.post("/api/transfer/confirm")
    def confirm_transfer(body: Optional[dict] = Body(default=None)) -> dict[str, Any]:
        if body:
            if "to_account" in body:
                session.to_account = str(body["to_account"])
            if "purpose" in body:
                session.purpose = str(body["purpose"])
            if "amount" in body:
                try:
                    session.amount = int(body["amount"])
                except (TypeError, ValueError):
                    raise HTTPException(status_code=400, detail="金額必須是正整數")

        if not str(session.to_account).strip():
            raise HTTPException(status_code=400, detail="請填寫收款帳號")
        if not isinstance(session.amount, int) or session.amount <= 0:
            raise HTTPException(status_code=400, detail="金額必須是正整數")

        if session.user_id is None:
            raise HTTPException(status_code=400, detail="請先載入情境")

        ctx = store.build_scoring_context(
            session.user_id,
            session.to_account,
            session.amount,
            session.purpose,
            session.clock.now(),
            session.call_on,
        )
        risk = scorer.score(ctx)
        session.risk = risk
        session.rule_hits = scorer.evaluate(ctx)  # 後台顯示各規則權重用；等級只看 risk
        session.conversation = None
        session.last_choice = None
        session.reset_followups()
        _reset_delays()  # 單人 Demo：新的一筆轉帳開始時清掉上一筆的延後紀錄

        transfer = Transfer(
            transfer_id=session.next_transfer_id(),
            from_account=session.user_id,
            to_account=session.to_account,
            amount=session.amount,
            purpose=session.purpose,
            status="",
        )
        session.transfer = transfer

        # 模型第二意見（任務 14.5）：只放進後台狀態；風險等級與後續流程完全不看它
        try:
            balance = store.get_account(session.user_id).get("balance", 0)
            session.second_opinion = second_opinion_payload(
                model, transfer, balance, session.clock.now(), risk.level
            )
        except Exception as exc:  # 第二意見絕不影響轉帳流程
            session.second_opinion = unavailable_payload(
                detail=f"推論時發生錯誤（{type(exc).__name__}）", risk_level=risk.level
            )

        entered_conversation = False
        opening: Optional[str] = None
        if risk.level == "LOW":
            transfer.status = STATUS_SENT
            session.screen = SCREEN_SUCCESS
            session.last_choice = "確認轉帳（低風險直接放行）"
        elif risk.level == "MEDIUM":
            transfer.status = ""  # 尚未決定，提示卡等待使用者選擇
            session.screen = SCREEN_MEDIUM
        elif risk.level == "HIGH":
            # 暫停轉帳（狀態留空＝尚未決定），開啟一分鐘對話；開場是固定模板，不呼叫 LLM
            engine = ConversationEngine(factory(), playbook, risk, line_matcher=matcher)
            opening = engine.start(risk, amount=transfer.amount)
            session.conversation = engine
            session.screen = SCREEN_CONVERSATION
            entered_conversation = True
        else:  # BLOCK
            transfer.status = STATUS_BLOCKED
            session.screen = SCREEN_BLOCKED
            session.last_choice = "系統擋下（命中警示帳戶名單）"

        kpi_history.append(
            {
                "transfer": transfer,
                "risk": risk,
                "conversation": session.conversation,
                "owner": session.owner or "",
                "sim_time": session.clock.now().isoformat(),
                "followup": {"recheck": None, "recheck_scores": None, "handoffs": 0, "results": [], "reported": False},
            }
        )
        app_transfers.append((transfer, session.clock.now().isoformat()))

        logger.write(
            AuditEvent(
                event_type="score",
                transfer=_transfer_payload(),
                score=risk.score,
                level=risk.level,
                reasons=risk.reasons,
                entered_conversation=entered_conversation,
                conversation_rounds=0,
                llm_analysis=None,
                is_fallback=False,
                user_choice="確認轉帳" if risk.level == "LOW" else None,
            )
        )
        if risk.level == "BLOCK":
            # 擋下事件：理由第一條為「收款帳號命中警示帳戶名單」（任務 15.1）
            logger.write(
                AuditEvent(
                    event_type="block",
                    transfer=_transfer_payload(),
                    **_evaluation_fields(),
                )
            )
        if entered_conversation:
            logger.write(
                AuditEvent(
                    event_type="enter_conversation",
                    transfer=_transfer_payload(),
                    score=risk.score,
                    level=risk.level,
                    reasons=risk.reasons,
                    entered_conversation=True,
                    conversation_rounds=0,
                    llm_analysis=None,
                    is_fallback=False,
                )
            )

        return {
            "risk": _risk_payload(),
            "screen": session.screen,
            "transfer": _transfer_payload(),
            "opening": opening,
            "conversation": _conversation_payload(),
        }

    @app.post("/api/conversation/reply")
    def conversation_reply(body: Optional[dict] = Body(default=None)) -> dict[str, Any]:
        conv = session.conversation
        transfer = session.transfer
        if conv is None or transfer is None or _level() != "HIGH":
            raise HTTPException(status_code=409, detail="目前沒有進行中的一分鐘對話")
        if transfer.status != "" or session.screen != SCREEN_CONVERSATION:
            raise HTTPException(status_code=409, detail="目前不在一分鐘對話畫面，無法回覆")

        text = str((body or {}).get("text", "") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="請輸入回覆內容")
        if len(text) > MAX_REPLY_CHARS:
            raise HTTPException(status_code=400, detail=f"回覆內容請在 {MAX_REPLY_CHARS} 字以內")
        if conv.finished:
            raise HTTPException(status_code=409, detail="對話已滿 4 輪，請從下方按鈕選擇")

        try:
            turn = conv.reply(text)
        except ConversationClosedError:
            raise HTTPException(status_code=409, detail="對話已滿 4 輪，請從下方按鈕選擇")

        logger.write(
            AuditEvent(
                event_type="turn",
                transfer=_transfer_payload(),
                level=_level(),
                entered_conversation=True,
                conversation_rounds=turn.round,
                llm_analysis=turn.analysis_summary(),
                is_fallback=turn.is_fallback,
            )
        )
        return {
            "turn": turn.to_payload(),
            "conversation": _conversation_payload(),
            "screen": session.screen,
        }

    @app.post("/api/conversation/paste")
    def conversation_paste(body: Optional[dict] = Body(default=None)) -> dict[str, Any]:
        conv = session.conversation
        transfer = session.transfer
        if conv is None or transfer is None or _level() != "HIGH":
            raise HTTPException(status_code=409, detail="目前沒有進行中的一分鐘對話")
        if transfer.status != "" or session.screen != SCREEN_CONVERSATION:
            raise HTTPException(status_code=409, detail="目前不在一分鐘對話畫面，無法貼上訊息")
        # 超過上限或滿 4 輪時直接拒絕，不呼叫 LLM（需求 13.17）
        if conv.paste_disabled:
            raise HTTPException(status_code=409, detail=conv.paste_disabled_reason)

        text = str((body or {}).get("text", "") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="請貼上對方傳的訊息")
        if len(text) > MAX_PASTE_CHARS:
            raise HTTPException(status_code=400, detail=f"貼上的訊息請在 {MAX_PASTE_CHARS} 字以內")

        try:
            result = conv.paste(text)
        except PasteRejectedError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

        # 稽核只記命中的 ID，不保存貼上的原文（需求 13.8）
        logger.write(
            AuditEvent(
                event_type="paste_165_hit" if result.hit_165 else "paste",
                transfer=_transfer_payload(),
                level=_level(),
                entered_conversation=True,
                conversation_rounds=conv.rounds,
                llm_analysis=result.analysis_summary(),
                is_fallback=result.is_fallback,
                matched_line_ids=list(result.matched_line_ids),
            )
        )
        return {
            "paste": result.to_payload(),
            "conversation": _conversation_payload(),
            "screen": session.screen,
            **_paste_state(),
        }

    @app.post("/api/conversation/decision")
    def decision(body: dict = Body(...)) -> dict[str, Any]:
        action = _norm_action(str(body.get("action", "")).strip())
        transfer = session.transfer
        level = _level()
        if not action:
            raise HTTPException(status_code=400, detail="缺少 action")

        if action in ("取消轉帳", "取消"):
            t = session.transfer
            if t is None:
                raise HTTPException(status_code=400, detail="目前沒有待處理的轉帳")
            if t.status in (STATUS_SENT, STATUS_BLOCKED):
                raise HTTPException(status_code=409, detail=f"這筆轉帳已經{t.status}，無法取消")
            if t.status == STATUS_DELAYED:
                # 延後中的轉帳由 DelayManager 取消（稽核在 DelayManager 內寫入）
                _delay_call(lambda: delays.cancel(t, action))
                session.screen = SCREEN_CANCELLED
            else:
                t.status = STATUS_CANCELLED
                session.screen = SCREEN_CANCELLED
                logger.write(
                    AuditEvent(
                        event_type="cancel",
                        transfer=_transfer_payload(),
                        user_choice=action,
                        **_evaluation_fields(),
                    )
                )
            session.last_choice = action

        elif action == "仍要轉帳" and level != "HIGH":
            # 中風險提示卡：由使用者決定，直接送出
            t = _require_pending_transfer()
            t.status = STATUS_SENT
            session.screen = SCREEN_SUCCESS
            session.last_choice = "仍要轉帳"
            logger.write(
                AuditEvent(
                    event_type="send",
                    transfer=_transfer_payload(),
                    user_choice="仍要轉帳",
                    **_evaluation_fields(),
                )
            )

        elif action in ("我已確認，仍要轉帳", "我已確認仍要轉帳", "仍要轉帳"):
            # 高風險（一分鐘對話、重新評估後變高風險）：要再確認一次才送出（需求 10.7）
            t = _require_pending_transfer()
            allowed = (SCREEN_CONVERSATION, SCREEN_RECONFIRM, SCREEN_RECHECK_RESULT)
            if level != "HIGH" or session.screen not in allowed:
                raise HTTPException(status_code=409, detail="目前不在一分鐘對話中")
            if session.screen != SCREEN_RECONFIRM:
                session.reconfirm_from = session.screen
            session.screen = SCREEN_RECONFIRM
            session.last_choice = "我已確認，仍要轉帳"
            logger.write(
                AuditEvent(
                    event_type="reconfirm",
                    transfer=_transfer_payload(),
                    user_choice="我已確認，仍要轉帳",
                    **_evaluation_fields(),
                )
            )

        elif action == "確認送出":
            t = _require_pending_transfer()
            if session.screen != SCREEN_RECONFIRM:
                raise HTTPException(status_code=409, detail="請先按「我已確認，仍要轉帳」")
            t.status = STATUS_SENT
            session.screen = SCREEN_SUCCESS
            session.last_choice = "確認送出"
            logger.write(
                AuditEvent(
                    event_type="send",
                    transfer=_transfer_payload(),
                    user_choice="確認送出",
                    **_evaluation_fields(),
                )
            )

        elif action == "返回":
            _require_pending_transfer()
            # 從哪個畫面按「我已確認，仍要轉帳」就回到哪裡（一分鐘對話或重新評估結果）
            back = session.reconfirm_from or (SCREEN_CONVERSATION if session.conversation is not None else None)
            if session.screen != SCREEN_RECONFIRM or back is None:
                raise HTTPException(status_code=409, detail="目前沒有可以返回的一分鐘對話")
            if back == SCREEN_CONVERSATION and session.conversation is None:
                raise HTTPException(status_code=409, detail="目前沒有可以返回的一分鐘對話")
            session.screen = back
            session.last_choice = "返回"
            logger.write(
                AuditEvent(
                    event_type="reconfirm_back",
                    transfer=_transfer_payload(),
                    user_choice="返回",
                    **_evaluation_fields(),
                )
            )

        elif action == "延後24小時":
            # 一分鐘對話按「延後 24 小時」→ DelayManager.delay（需求 10.11、15.1）
            t = _require_pending_transfer(allow_delayed=True)
            if t.status == STATUS_DELAYED:
                rec = _current_delay()  # 已是延後中：維持原本的期限
            elif level != "HIGH" and session.screen != SCREEN_RECHECK_RESULT:
                raise HTTPException(status_code=409, detail="目前沒有可以延後的轉帳")
            else:
                rec = _delay_call(lambda: delays.delay(t, source="延後24小時", **_delay_inputs()))
            session.screen = _delay_screen(rec)
            session.last_choice = "延後 24 小時"

        elif action == SOURCE_HANDOFF:
            # 一分鐘對話或重新評估結果按「轉接真人專員」→ 延後中 + 轉接畫面（需求 25）
            _request_handoff()

        elif action == "撥打165":
            if transfer is None:
                session.screen = SCREEN_DIALING
            else:
                # 一分鐘對話與中風險提示卡：先延後（需求 10.14、9.7）；延後中：期限不變（需求 15.9）；
                # 已擋下：維持已擋下（需求 14.6）。稽核在 DelayManager 內寫入。
                _delay_call(lambda: delays.call_165(transfer, **_delay_inputs()))
                session.screen = SCREEN_DIALING
                session.last_choice = "撥打 165"

        elif action == "結束通話":
            status = transfer.status if transfer is not None else None
            rec = _current_delay()
            if status == STATUS_BLOCKED:
                session.screen = SCREEN_BLOCKED
            elif status == STATUS_DELAYED:
                # 回到延後中畫面；從 24 小時後確認畫面撥出時回到該確認畫面
                session.screen = _delay_screen(rec)
            elif status == STATUS_SENT:
                session.screen = SCREEN_SUCCESS
            elif status == STATUS_CANCELLED and rec is not None and rec.auto_cancelled:
                session.screen = SCREEN_AUTO_CANCELLED
            elif status == STATUS_CANCELLED:
                session.screen = SCREEN_CANCELLED
            elif status == "" and level == "MEDIUM":
                session.screen = SCREEN_MEDIUM
            elif status == "" and level == "HIGH" and session.conversation is not None:
                session.screen = SCREEN_CONVERSATION
            else:
                session.screen = SCREEN_BLOCKED

        else:
            raise HTTPException(status_code=400, detail="尚未支援的操作")

        return {
            "screen": session.screen,
            "transfer": _transfer_payload(),
            "conversation": _conversation_payload(),
        }

    @app.post("/api/conversation/handoff")
    def conversation_handoff() -> dict[str, Any]:
        """「轉接真人專員」的專用端點，行為與 decision action「轉接真人專員」相同（需求 25）。"""
        _request_handoff()
        return _delay_response({"conversation": _conversation_payload()})

    # -- 中風險「幫我確認一下」：3 個問題後依規則重新評估 ------------------------

    def _recheck_response() -> dict[str, Any]:
        return {
            "screen": session.screen,
            "risk": _risk_payload(),
            "base_risk": _base_risk_payload(),
            "recheck": session.recheck.to_payload() if session.recheck is not None else None,
            "transfer": _transfer_payload(),
        }

    @app.post("/api/recheck/start")
    def recheck_start() -> dict[str, Any]:
        t = _require_pending_transfer()
        if session.risk is None or session.risk.level != "MEDIUM" or session.screen != SCREEN_MEDIUM:
            raise HTTPException(status_code=409, detail="只有中風險提示卡可以開始確認")
        session.recheck = Recheck(session.risk, t.purpose, t.amount)
        session.screen = SCREEN_RECHECK
        session.last_choice = "幫我確認一下"
        logger.write(
            AuditEvent(event_type="recheck_start", transfer=_transfer_payload(), user_choice="幫我確認一下", **_evaluation_fields())
        )
        return _recheck_response()

    @app.post("/api/recheck/answer")
    def recheck_answer(body: Optional[dict] = Body(default=None)) -> dict[str, Any]:
        _require_pending_transfer()
        rc = session.recheck
        if rc is None or session.screen != SCREEN_RECHECK or rc.finished:
            raise HTTPException(status_code=409, detail="目前沒有進行中的確認問題")
        text = str((body or {}).get("text", "") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="請選擇或輸入答案")
        if len(text) > MAX_REPLY_CHARS:
            raise HTTPException(status_code=400, detail=f"回覆內容請在 {MAX_REPLY_CHARS} 字以內")
        ans = rc.answer(text)
        # 稽核只記對應到的選項與加減分，不記使用者打的原文
        logger.write(
            AuditEvent(
                event_type="recheck_answer",
                transfer=_transfer_payload(),
                user_choice=f"{ans.qid}:{ans.option}（{ans.delta:+d}）",
                level=_level(),
            )
        )
        if rc.finished and rc.result is not None:
            session.base_risk = session.risk
            session.risk = rc.result
            session.screen = SCREEN_RECHECK_RESULT
            fu = _kpi_followup()
            if fu is not None:
                fu["recheck"] = (session.base_risk.level, rc.result.level)
                fu["recheck_scores"] = (session.base_risk.score, rc.result.score)
            logger.write(
                AuditEvent(event_type="recheck_result", transfer=_transfer_payload(), **_evaluation_fields())
            )
        return _recheck_response()

    # -- 擋下後通報收款人：只記錄對方在哪裡聯絡，交給專員審查 ------------------------

    @app.post("/api/block/report")
    def block_report(body: dict = Body(...)) -> dict[str, Any]:
        channel = str((body or {}).get("channel", "")).strip()
        if channel not in REPORT_CHANNELS:
            raise HTTPException(status_code=400, detail="聯絡管道只能是：" + "、".join(REPORT_CHANNELS))
        t = session.transfer
        if t is None or t.status != STATUS_BLOCKED:
            raise HTTPException(status_code=409, detail="只有被擋下的轉帳可以通報收款人")
        if session.report is not None:
            raise HTTPException(status_code=409, detail="這筆已經通報過了")
        session.report = {"channel": channel, "at": session.clock.now().isoformat()}
        payee_reports.setdefault(t.to_account, []).append({"transfer_id": t.transfer_id, **session.report})
        fu = _kpi_followup()
        if fu is not None:
            fu["reported"] = True
        session.last_choice = "系統擋下；使用者通報收款人"
        logger.write(
            AuditEvent(event_type="report_payee", transfer=_transfer_payload(), user_choice=channel, **_evaluation_fields())
        )
        return {"screen": session.screen, "block": _block_payload(), "transfer": _transfer_payload()}

    # -- 延後 24 小時：快轉、24 小時後確認、取消（任務 10.3）--------------------

    @app.post("/api/delay/fast-forward")
    def delay_fast_forward() -> dict[str, Any]:
        """Demo 控制列「快轉 24 小時」：SimClock 加 24 小時 → 48 小時自動取消 → 到期就問確認提問。"""
        t, rec = _require_open_delay()
        session.clock.advance(timedelta(hours=24))
        cancelled = delays.tick_auto_cancel()
        prompt: Optional[str] = None
        if t.transfer_id in cancelled:
            session.screen = SCREEN_AUTO_CANCELLED
            session.last_choice = "48 小時未回應（自動取消）"
        else:
            prompt = delays.check_due(t)
            session.screen = _delay_screen(rec)
        return _delay_response({"prompt": prompt, "auto_cancelled": t.transfer_id in cancelled})

    @app.post("/api/delay/answer")
    def delay_answer(body: dict = Body(...)) -> dict[str, Any]:
        """24 小時後確認畫面：有／沒有，以及後續的取消、仍要轉帳、確認送出、返回。"""
        answer = _norm_action(str(body.get("answer", "")).strip())
        if not answer:
            raise HTTPException(status_code=400, detail="缺少 answer")
        t, rec = _require_open_delay()
        _delay_call(lambda: delays.answer(t, answer))
        session.last_choice = answer
        if t.status == STATUS_SENT:
            session.screen = SCREEN_SUCCESS
        elif t.status == STATUS_CANCELLED:
            session.screen = SCREEN_CANCELLED
        else:
            session.screen = _delay_screen(rec)
        message: Optional[dict[str, str]] = None
        if rec.phase == PHASE_YES:
            title, text = rec.answer_yes_text()
            message = {"title": title, "body": text}
        return _delay_response({"message": message})

    @app.post("/api/delay/cancel")
    def delay_cancel() -> dict[str, Any]:
        """延後中畫面的「取消這筆轉帳」（需求 15.3、15.4）。"""
        t, _ = _require_open_delay()
        _delay_call(lambda: delays.cancel(t, "取消這筆轉帳"))
        session.screen = SCREEN_CANCELLED
        session.last_choice = "取消這筆轉帳"
        return _delay_response()

    # -- 專員關懷電話（任務 10.3、10.6）-----------------------------------------

    def _care_call_target(body: Optional[dict]) -> DelayRecord:
        tid = (body or {}).get("transfer_id")
        rec = delays.get(str(tid)) if tid else _current_delay()
        if rec is None or not rec.is_open:
            raise HTTPException(status_code=409, detail="目前沒有延後中的轉帳可以撥打關懷電話")
        return rec

    @app.post("/api/backoffice/care-call")
    def care_call(body: Optional[dict] = Body(default=None)) -> dict[str, Any]:
        """專員按「撥打關懷電話」→ 手機切到 App 內來電驗證畫面（模擬，不撥真的電話）。"""
        rec = _care_call_target(body)
        _delay_call(lambda: delays.start_care_call(rec.transfer))
        if session.transfer is rec.transfer:
            session.screen = SCREEN_CARE_CALL
        return _delay_response({"verify_lines": list(CARE_CALL_VERIFY_LINES)})

    @app.post("/api/backoffice/care-call/result")
    def care_call_result(body: dict = Body(...)) -> dict[str, Any]:
        """專員記錄通話結果；只接受三種結果，沒有任何送出轉帳的參數（需求 16.3、16.4）。"""
        result = normalize_care_result(body.get("result"))
        if result is None:
            raise HTTPException(
                status_code=400, detail="通話結果只能是：" + "／".join(CARE_CALL_RESULTS)
            )
        rec = _care_call_target(body)
        _delay_call(lambda: delays.record_care_call(rec.transfer, result))
        if rec.handoff_requested:
            # 使用者要求的真人專員接手後的結果，計入營運 KPI 的「專員轉接」
            fu = _kpi_followup(rec.transfer)
            if fu is not None:
                fu["results"].append(KPI_AGENT_RESULTS[result])
        if session.transfer is rec.transfer and session.screen == SCREEN_CARE_CALL:
            session.screen = _delay_screen(rec)
        return _delay_response({"care_call_result": result})

    @app.post("/api/backoffice/kpi/reset")
    def kpi_reset() -> dict[str, Any]:
        """後台「重設統計」：只清掉營運 KPI，不影響目前的轉帳、對話與延後中清單。"""
        kpi_history.clear()
        delay_archive.clear()
        payee_reports.clear()
        return _kpi_payload(_mule_payload())

    @app.get("/api/state")
    def get_state() -> dict[str, Any]:
        return _state_payload()

    # -- 三個網址：/phone、/backoffice 回傳同一份 index.html，由 app.js 依路徑選版面 ------

    def _index_response() -> FileResponse:
        if not os.path.isfile(INDEX_HTML):
            raise HTTPException(status_code=404, detail="找不到網頁檔案")
        return FileResponse(INDEX_HTML, media_type="text/html; charset=utf-8")

    @app.get("/phone", include_in_schema=False)
    @app.get("/phone/", include_in_schema=False)
    def phone_view() -> FileResponse:
        return _index_response()

    @app.get("/backoffice", include_in_schema=False)
    @app.get("/backoffice/", include_in_schema=False)
    def backoffice_view() -> FileResponse:
        return _index_response()

    if os.path.isdir(STATIC_DIR):
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

    return app


app = create_app()
