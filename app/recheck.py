"""中風險「幫我確認一下」：用 3 個問題補充資訊，依規則重新評估風險。

設計原則（與風險評分器一致）：
- 重新評估只用固定規則，不交給 LLM：每個答案有固定的加減分與理由，可解釋、可重現。
- 分數 = 原本的規則分數 + 各答案的加減分，夾在 0–100；等級門檻與評分器相同
  （LOW ≤ 29、MEDIUM ≤ 59、HIGH ≥ 60）。不會產生 BLOCK（只有警示帳戶名單會擋下）。
- 使用者可以點選答案，也可以自己打字；打字時用關鍵字對應到最接近的選項，對不上就當「不確定」（0 分）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from app.models import RiskResult
from app.risk_scorer import level_for_score


@dataclass(frozen=True)
class CheckOption:
    label: str
    delta: int
    reason: str = ""  # 顯示在重新評估結果的理由；不確定時留空
    keywords: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckQuestion:
    qid: str
    text: str
    options: tuple[CheckOption, ...]


UNSURE = CheckOption("不太確定", 0, "", ("不確定", "不知道", "不清楚", "忘了", "不太確定"))

# --- 題庫：依轉帳用途挑一組 --------------------------------------------------

ONLINE_SHOPPING: tuple[CheckQuestion, ...] = (
    CheckQuestion(
        "where",
        "你是在哪裡跟這位賣家聯絡的？",
        (
            CheckOption("在拍賣平台上，訊息都在平台裡", -10, "交易訊息都在拍賣平台內", ("平台", "拍賣", "網站", "站內")),
            CheckOption("對方叫我加 LINE 私下聊", 20, "賣家把交易帶離平台，改用 LINE 私下聯絡", ("LINE", "line", "私下", "加好友", "私訊")),
            CheckOption("社群社團的貼文", 10, "在社群貼文認識賣家，沒有平台保障", ("社群", "社團", "貼文", "群組")),
            UNSURE,
        ),
    ),
    CheckQuestion(
        "off_platform",
        "賣家有沒有要你不要用平台付款，改成直接匯款到這個帳戶？",
        (
            CheckOption("有", 20, "賣家要求不用平台付款，改成直接匯款", ("有", "是", "對", "要我")),
            CheckOption("沒有", -5, "", ("沒有", "沒", "不是", "否")),
            UNSURE,
        ),
    ),
    CheckQuestion(
        "pressure",
        "價格有沒有比行情便宜很多，或催你今天一定要先匯款？",
        (
            CheckOption("有", 15, "價格異常便宜，或被催促先匯款", ("有", "便宜", "催", "今天", "趕快")),
            CheckOption("沒有", -10, "價格合理，也沒有被催促", ("沒有", "沒", "不會", "合理")),
            UNSURE,
        ),
    ),
)

INVESTMENT: tuple[CheckQuestion, ...] = (
    CheckQuestion(
        "fee",
        "這筆錢是第一次投資入金，還是要領回獲利前先付的費用？",
        (
            CheckOption("要先繳保證金或手續費才能出金", 25, "要先付費用才能領回獲利", ("保證金", "手續費", "出金", "稅", "解凍")),
            CheckOption("第一次投資入金", 10, "第一次匯款給這個投資管道", ("第一次", "入金")),
            CheckOption("都不是", -5, "", ("都不是", "不是")),
            UNSURE,
        ),
    ),
    CheckQuestion(
        "group",
        "帶你投資的人，是在 LINE 群組或網路上認識的嗎？",
        (
            CheckOption("是", 20, "在 LINE 群組或網路上認識帶投資的人", ("是", "對", "LINE", "line", "群組", "網路")),
            CheckOption("不是", -5, "", ("不是", "沒有", "否")),
            UNSURE,
        ),
    ),
    CheckQuestion(
        "promise",
        "對方有沒有保證獲利，或催你今天一定要匯款？",
        (
            CheckOption("有", 15, "對方保證獲利或催促匯款", ("有", "保證", "催", "今天")),
            CheckOption("沒有", -5, "", ("沒有", "沒", "不會")),
            UNSURE,
        ),
    ),
)

GENERIC: tuple[CheckQuestion, ...] = (
    CheckQuestion(
        "who",
        "這個收款人是你認識的人或店家嗎？",
        (
            CheckOption("認識，見過面", -10, "收款人是見過面的人或店家", ("認識", "見過", "朋友", "家人", "店家")),
            CheckOption("網路上認識的", 15, "收款人是網路上認識的人", ("網路", "LINE", "line", "社群")),
            CheckOption("不認識", 10, "不認識收款人", ("不認識",)),
            UNSURE,
        ),
    ),
    CheckQuestion(
        "pressure",
        "有沒有人催你今天一定要匯款，或叫你不要告訴別人？",
        (
            CheckOption("有", 20, "被催促匯款或被要求保密", ("有", "催", "不要告訴", "保密")),
            CheckOption("沒有", -10, "沒有被催促或要求保密", ("沒有", "沒", "不會")),
            UNSURE,
        ),
    ),
    CheckQuestion(
        "verified",
        "你有用對方給的方式以外的管道，確認過對方身分嗎？",
        (
            CheckOption("有", -10, "已用其他管道確認對方身分", ("有", "確認過", "打電話", "查過")),
            CheckOption("沒有", 10, "沒有用其他管道確認對方身分", ("沒有", "沒", "還沒")),
            UNSURE,
        ),
    ),
)

TOPIC_SHOPPING = "網購"
TOPIC_INVESTMENT = "投資"
TOPIC_GENERIC = "一般"

_SHOPPING_WORDS = ("網拍", "網購", "二手", "購物", "拍賣", "訂金", "門票", "票")
_INVESTMENT_WORDS = ("投資", "保證金", "出金", "獲利", "入金")


def pick_questions(purpose: str) -> tuple[str, tuple[CheckQuestion, ...]]:
    """依轉帳用途挑題庫：網購、投資，其他用一般題。"""
    text = purpose or ""
    if any(w in text for w in _INVESTMENT_WORDS):
        return TOPIC_INVESTMENT, INVESTMENT
    if any(w in text for w in _SHOPPING_WORDS):
        return TOPIC_SHOPPING, ONLINE_SHOPPING
    return TOPIC_GENERIC, GENERIC


def match_option(question: CheckQuestion, text: str) -> CheckOption:
    """點選的答案完全等於選項文字；打字時取命中關鍵字最長的選項，都沒命中就是「不太確定」。"""
    t = (text or "").strip()
    for opt in question.options:
        if t == opt.label:
            return opt
    best: Optional[CheckOption] = None
    best_len = 0
    for opt in question.options:
        for kw in opt.keywords:
            if kw and kw in t and len(kw) > best_len:
                best, best_len = opt, len(kw)
    return best or UNSURE


@dataclass
class CheckAnswer:
    qid: str
    question: str
    user_text: str
    option: str
    delta: int
    reason: str

    def to_payload(self) -> dict[str, Any]:
        return {
            "qid": self.qid,
            "question": self.question,
            "user_text": self.user_text,
            "option": self.option,
            "delta": self.delta,
            "reason": self.reason,
        }


ACK_BY_SIGN = {1: "了解，這點我記下來了。", 0: "沒關係，不確定也可以。", -1: "好，這樣比較安心。"}


def _fmt_amount(n: int) -> str:
    return f"{n:,}"


class Recheck:
    """一場「幫我確認一下」：依序問 3 題，答完後重新評估。"""

    def __init__(self, base_risk: RiskResult, purpose: str, amount: int) -> None:
        self.base_risk = base_risk
        self.amount = amount
        self.topic, self.questions = pick_questions(purpose)
        self.answers: list[CheckAnswer] = []
        self.result: Optional[RiskResult] = None
        reason = (base_risk.reasons[0] if base_risk.reasons else "這筆轉帳和你平常的習慣不太一樣").rstrip("。")
        self.intro: list[str] = [
            f"我是示範銀行的轉帳守門員。這筆 {_fmt_amount(amount)} 元還沒有轉出。",
            f"我注意到{reason}。想問你 {len(self.questions)} 個問題，大約 30 秒，答完我會重新評估一次。",
        ]

    @property
    def finished(self) -> bool:
        return len(self.answers) >= len(self.questions)

    @property
    def current(self) -> Optional[CheckQuestion]:
        return None if self.finished else self.questions[len(self.answers)]

    def answer(self, text: str) -> CheckAnswer:
        q = self.current
        if q is None:
            raise ValueError("問題都回答完了")
        t = (text or "").strip()
        if not t:
            raise ValueError("請選擇或輸入答案")
        opt = match_option(q, t)
        ans = CheckAnswer(q.qid, q.text, t, opt.label, opt.delta, opt.reason)
        self.answers.append(ans)
        if self.finished:
            self.result = self._evaluate()
        return ans

    def _evaluate(self) -> RiskResult:
        base = self.base_risk
        total = sum(a.delta for a in self.answers)
        score = max(0, min(100, base.score + total))
        level = level_for_score(score)
        raised = sorted((a for a in self.answers if a.delta > 0 and a.reason), key=lambda a: -a.delta)
        # 理由：使用者補充的風險在前（依加分排序），再接原本的規則理由
        reasons = [f"你說：{a.reason}" for a in raised] + list(base.reasons)
        hit_rules = list(base.hit_rules) + [f"Q:{a.qid}" for a in raised]
        return RiskResult(score=score, level=level, reasons=reasons, hit_rules=hit_rules)

    # -- 給手機與後台 --------------------------------------------------------

    def messages(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "assistant", "text": t, "kind": "opening"} for t in self.intro]
        for i, q in enumerate(self.questions):
            if i > len(self.answers):
                break
            if i < len(self.answers) or not self.finished:
                out.append({"role": "assistant", "text": q.text, "kind": "question", "qid": q.qid})
            if i < len(self.answers):
                a = self.answers[i]
                out.append({"role": "user", "text": a.user_text})
                if i + 1 < len(self.questions):
                    sign = (a.delta > 0) - (a.delta < 0)
                    out.append({"role": "assistant", "text": ACK_BY_SIGN[sign], "kind": "ack"})
        if self.result is not None:
            out.append({"role": "assistant", "text": self.summary(), "kind": "summary"})
        return out

    def summary(self) -> str:
        if self.result is None:
            return ""
        old, new = self.base_risk, self.result
        if new.score > old.score and new.level != old.level:
            trend = "風險提高了"
        elif new.score < old.score and new.level != old.level:
            trend = "風險降低了"
        else:
            trend = "風險差不多"
        return f"謝謝你。重新評估完成：{trend}（{old.score} → {new.score} 分）。"

    def to_payload(self) -> dict[str, Any]:
        q = self.current
        return {
            "topic": self.topic,
            "total": len(self.questions),
            "answered": len(self.answers),
            "finished": self.finished,
            "current": None
            if q is None
            else {"qid": q.qid, "text": q.text, "options": [o.label for o in q.options]},
            "messages": self.messages(),
            "answers": [a.to_payload() for a in self.answers],
            "base": {"score": self.base_risk.score, "level": self.base_risk.level},
            "result": None
            if self.result is None
            else {
                "score": self.result.score,
                "level": self.result.level,
                "reasons": list(self.result.reasons),
            },
            "lowered": [a.reason for a in self.answers if a.delta < 0 and a.reason],
            "summary": self.summary(),
        }
