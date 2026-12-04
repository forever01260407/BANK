"""營運 KPI：銀行端看守門員「有沒有用、打擾多少人」。

純函式：輸入每筆轉帳的結果摘要（KpiEntry），輸出後台面板要顯示的指標。
數字全部來自這次執行實際跑過的轉帳（Demo 用合成資料），不另外編造統計。

指標定義：
- 打擾率：等級不是 LOW 的筆數 ÷ 評估筆數（需要使用者多做一步的比例）。
- 守住的金額：最後狀態是「已擋下」或「已取消」（含 48 小時自動取消）的金額合計。
- 警示後仍送出：中、高風險且已有最後決定的轉帳中，最後仍送出的比例。
- 備援回覆比例：一分鐘對話中，改用備援回覆的 LLM 回合 ÷ 全部 LLM 回合（回覆與貼上）。
- 重新評估：中風險按「幫我確認一下」並答完的筆數，以及其中等級提高、降低的筆數。
- 專員轉接：使用者要求真人專員的次數，與專員關懷電話的結果（確認是詐騙／使用者仍要轉帳／未接通）。
- 各等級處理結果：每個等級（以第一次評估為準）最後送出、取消、擋下、待決定各幾筆。
- 轉帳紀錄：每筆轉帳經過的步驟（journey）與結果，最新的在上面。
- 誤擋率需要使用者申訴或事後確認才算得出來，這裡不計算。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional

from app.models import LEVELS, STATUS_BLOCKED, STATUS_CANCELLED, STATUS_DELAYED, STATUS_SENT

WARNED_LEVELS = ("MEDIUM", "HIGH")


@dataclass(frozen=True)
class KpiEntry:
    amount: int
    level: str
    status: str  # 已送出／已取消／已擋下／延後中；空字串＝尚未決定
    entered_conversation: bool = False
    rounds: int = 0
    llm_calls: int = 0
    fallback_calls: int = 0
    hits_165: int = 0
    delayed: bool = False
    auto_cancelled: bool = False
    care_calls: int = 0
    recheck: Optional[tuple[str, str]] = None  # （原本等級, 重新評估後等級）；沒有重新評估時為 None
    handoffs: int = 0
    agent_results: tuple[str, ...] = ()  # scam／still_send／no_answer
    # 轉帳紀錄表用（不影響上面的指標）
    ref: str = ""
    sim_time: str = ""
    owner: str = ""
    to_account: str = ""
    score: Optional[int] = None
    recheck_scores: Optional[tuple[int, int]] = None  # （原本分數, 重新評估後分數）
    reported: bool = False  # 擋下後使用者通報收款人


def _rate(num: int, den: int) -> Optional[float]:
    return round(num / den, 4) if den else None


# 結果分類：送出／取消（含 48 小時自動取消）／擋下／待決定（含延後中）
OUTCOME_KEYS = ("sent", "cancelled", "blocked", "open")
STATUS_LABEL_OPEN = "待決定"
AGENT_LABELS = {"scam": "確認是詐騙", "still_send": "使用者仍要轉帳", "no_answer": "未接通"}
LEVEL_FIRST_STEP = {
    "LOW": "直接放行",
    "MEDIUM": "中風險提示卡",
    "HIGH": "一分鐘對話",
    "BLOCK": "警示帳戶擋下",
}


def _outcome(status: str) -> str:
    if status == STATUS_SENT:
        return "sent"
    if status == STATUS_CANCELLED:
        return "cancelled"
    if status == STATUS_BLOCKED:
        return "blocked"
    return "open"


def journey(e: KpiEntry) -> list[str]:
    """這筆轉帳經過哪些步驟（給後台的轉帳紀錄表）。只描述發生過的事，不推測。"""
    steps = [LEVEL_FIRST_STEP.get(e.level, e.level)]
    if e.level == "HIGH" and e.entered_conversation:
        steps[0] = f"一分鐘對話 {e.rounds} 輪"
    if e.recheck is not None:
        if e.recheck_scores is not None:
            steps.append(f"幫我確認一下 {e.recheck_scores[0]}→{e.recheck_scores[1]} 分")
        else:
            steps.append("幫我確認一下")
    if e.hits_165:
        steps.append("貼上命中 165")
    if e.handoffs:
        if e.agent_results:
            steps.extend("專員：" + AGENT_LABELS.get(r, r) for r in e.agent_results)
        if len(e.agent_results) < e.handoffs:
            steps.append("專員：等待接聽")
    if e.delayed:
        steps.append("延後 24 小時")
        if e.care_calls:
            steps.append(f"關懷電話 {e.care_calls} 通")
        if e.auto_cancelled:
            steps.append("48 小時自動取消")
    if e.reported:
        steps.append("使用者通報收款人")
    return steps


def compute_kpis(entries: Iterable[KpiEntry]) -> dict[str, Any]:
    rows = list(entries)
    total = len(rows)

    by_level = {lv: 0 for lv in LEVELS}
    for e in rows:
        if e.level in by_level:
            by_level[e.level] += 1
    interrupted = total - by_level["LOW"]

    protected = sum(e.amount for e in rows if e.status in (STATUS_BLOCKED, STATUS_CANCELLED))
    sent = sum(e.amount for e in rows if e.status == STATUS_SENT)
    pending = sum(e.amount for e in rows if e.status in ("", STATUS_DELAYED))

    warned = [e for e in rows if e.level in WARNED_LEVELS]
    warned_decided = [e for e in warned if e.status in (STATUS_SENT, STATUS_CANCELLED)]
    warned_sent = sum(1 for e in warned_decided if e.status == STATUS_SENT)

    conv = [e for e in rows if e.entered_conversation]
    llm_calls = sum(e.llm_calls for e in conv)
    fallback_calls = sum(e.fallback_calls for e in conv)

    delayed = [e for e in rows if e.delayed]
    rechecked = [e for e in rows if e.recheck is not None]
    order = {lv: i for i, lv in enumerate(LEVELS)}
    results = [r for e in rows for r in e.agent_results]

    # 各等級的處理結果（等級以第一次評估為準）
    outcomes = {lv: {"total": 0, **{k: 0 for k in OUTCOME_KEYS}} for lv in LEVELS}
    for e in rows:
        if e.level in outcomes:
            outcomes[e.level]["total"] += 1
            outcomes[e.level][_outcome(e.status)] += 1

    blocked = [e for e in rows if e.level == "BLOCK"]
    log = [
        {
            "ref": e.ref,
            "sim_time": e.sim_time,
            "owner": e.owner,
            "to_account": e.to_account,
            "amount": e.amount,
            "level": e.level,
            "score": e.score,
            "final_level": e.recheck[1] if e.recheck is not None else e.level,
            "steps": journey(e),
            "outcome": _outcome(e.status),
            "status_label": e.status or STATUS_LABEL_OPEN,
        }
        for e in reversed(rows)
    ]

    return {
        "outcomes": outcomes,
        "log": log,
        "block": {
            "count": len(blocked),
            "reported": sum(1 for e in blocked if e.reported),
            "amount": sum(e.amount for e in blocked),
        },
        "total": total,
        "by_level": by_level,
        "interrupted": {"count": interrupted, "rate": _rate(interrupted, total)},
        "amounts": {"protected": protected, "sent": sent, "pending": pending},
        "warned": {
            "count": len(warned),
            "decided": len(warned_decided),
            "sent": warned_sent,
            "sent_rate": _rate(warned_sent, len(warned_decided)),
        },
        "conversation": {
            "entered": len(conv),
            "avg_rounds": round(sum(e.rounds for e in conv) / len(conv), 1) if conv else None,
            "llm_calls": llm_calls,
            "fallback_calls": fallback_calls,
            "fallback_rate": _rate(fallback_calls, llm_calls),
            "hits_165": sum(e.hits_165 for e in conv),
        },
        "delay": {
            "delayed": len(delayed),
            "cancelled": sum(1 for e in delayed if e.status == STATUS_CANCELLED),
            "auto_cancelled": sum(1 for e in delayed if e.auto_cancelled),
            "sent": sum(1 for e in delayed if e.status == STATUS_SENT),
            "open": sum(1 for e in delayed if e.status == STATUS_DELAYED),
            "care_calls": sum(e.care_calls for e in delayed),
        },
        "recheck": {
            "count": len(rechecked),
            "raised": sum(1 for e in rechecked if order[e.recheck[1]] > order[e.recheck[0]]),
            "lowered": sum(1 for e in rechecked if order[e.recheck[1]] < order[e.recheck[0]]),
        },
        "handoff": {
            "count": sum(e.handoffs for e in rows),
            "transfers": sum(1 for e in rows if e.handoffs),
            "scam": results.count("scam"),
            "still_send": results.count("still_send"),
            "no_answer": results.count("no_answer"),
            "cancelled": sum(1 for e in rows if e.handoffs and e.status == STATUS_CANCELLED),
        },
    }
