"""收款端人頭帳戶偵測：把守門員倒過來，看「錢進到哪裡」。

轉出端的風險評分（risk_scorer）看的是「這個人要把錢轉出去」；這裡看的是
收款帳戶自己的金流：開戶多久、多少人匯入、錢停留多久就被轉走、金流和申報收入
是否相符、有沒有頻繁 ATM 提領。

設計原則（與模型第二意見相同）：
- 純函式：只讀收款帳戶的合成資料，不做 I/O、不讀真實時鐘；相同輸入必定得到相同輸出。
- 只在銀行後台顯示，不改變轉帳的風險等級與手機畫面。
- 不會自動把帳戶列入警示名單；列為警示帳戶要由專員人工審查決定。
- 單一訊號不足以判定：多人匯入的早餐店、剛開戶的上班族都只會是「正常」。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional

# 分數門檻（與轉出端相同：0–29、30–59、60 以上）
MULE_LOW_MAX = 29
MULE_MEDIUM_MAX = 59

MULE_LEVEL_LABELS: dict[str, str] = {
    "LOW": "正常",
    "MEDIUM": "觀察",
    "HIGH": "疑似人頭帳戶",
}

# 規則代碼、繁體中文名稱與權重（M3 快進快出是人頭帳戶最典型的訊號，權重最高）
MULE_RULES: dict[str, tuple[str, int]] = {
    "M1": ("開戶天數短", 15),
    "M2": ("多人匯入", 15),
    "M3": ("快進快出", 25),
    "M4": ("匯入後幾乎全數轉出", 15),
    "M5": ("金流與申報收入不符", 20),
    "M6": ("匯款人多為首次往來", 10),
    "M7": ("頻繁 ATM 提領", 10),
}

# 規則門檻
NEW_ACCOUNT_DAYS = 30  # M1：開戶 30 天內
MANY_SENDERS = 10  # M2：近 24 小時 10 個以上不同的人匯入
FAST_HOLD_MINUTES = 30  # M3：錢平均停留 30 分鐘內就轉出
PASS_THROUGH_RATIO = 0.9  # M4：近 24 小時匯入的錢 9 成以上已轉出
INCOME_MULTIPLE = 5  # M5：24 小時匯入達申報月收入 5 倍以上
FIRST_TIME_RATIO = 0.8  # M6：匯款人 8 成以上是第一次往來
FIRST_TIME_MIN_SENDERS = 2  # M6：至少 2 個匯款人才看比例
ATM_WITHDRAWALS = 5  # M7：近 24 小時 ATM 提領 5 次以上

RECOMMEND_WATCHLISTED = "已列警示帳戶"
RECOMMEND_REVIEW = "建議送人工審查，評估列為警示帳戶"
RECOMMEND_WATCH = "列入觀察"
RECOMMEND_NONE = "無需處理"


def mule_level_for_score(score: int) -> str:
    if score <= MULE_LOW_MAX:
        return "LOW"
    if score <= MULE_MEDIUM_MAX:
        return "MEDIUM"
    return "HIGH"


@dataclass(frozen=True)
class MuleRuleHit:
    code: str
    name: str
    weight: int
    reason: str


@dataclass
class MuleResult:
    account_id: str
    declared_profile: str
    score: int
    level: str
    is_watchlisted: bool
    hits: list[MuleRuleHit] = field(default_factory=list)

    @property
    def level_label(self) -> str:
        return MULE_LEVEL_LABELS[self.level]

    @property
    def needs_review(self) -> bool:
        """疑似人頭帳戶、但還不在警示名單上：這是專員最該先看的帳戶。"""
        return self.level == "HIGH" and not self.is_watchlisted

    @property
    def recommendation(self) -> str:
        if self.is_watchlisted:
            return RECOMMEND_WATCHLISTED
        if self.level == "HIGH":
            return RECOMMEND_REVIEW
        if self.level == "MEDIUM":
            return RECOMMEND_WATCH
        return RECOMMEND_NONE

    def to_payload(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "declared_profile": self.declared_profile,
            "score": self.score,
            "level": self.level,
            "level_label": self.level_label,
            "is_watchlisted": self.is_watchlisted,
            "needs_review": self.needs_review,
            "recommendation": self.recommendation,
            "rules": [
                {"code": h.code, "name": h.name, "weight": h.weight, "reason": h.reason}
                for h in self.hits
            ],
            "reasons": [h.reason for h in self.hits],
        }


def _num(profile: Mapping[str, Any], key: str) -> Optional[float]:
    """讀數值欄位；缺值、null、布林或無法轉成數字時當作沒有資料。"""
    value = profile.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt_amount(n: float) -> str:
    return f"{int(round(n)):,}"


def _fmt_multiple(r: float) -> str:
    r = round(r, 1)
    return str(int(r)) if r == int(r) else f"{r:.1f}"


def _hit(code: str, reason: str) -> tuple[str, MuleRuleHit]:
    name, weight = MULE_RULES[code]
    return code, MuleRuleHit(code=code, name=name, weight=weight, reason=reason)


def evaluate_payee(profile: Mapping[str, Any], is_watchlisted: bool = False) -> MuleResult:
    """依 M1–M7 評估一個收款帳戶。命中規則依權重由高到低、同分依規則代碼排序。"""
    raw: list[tuple[str, MuleRuleHit]] = []

    opened = _num(profile, "opened_days_ago")
    if opened is not None and opened <= NEW_ACCOUNT_DAYS:
        raw.append(_hit("M1", f"開戶僅 {int(opened)} 天"))

    senders = _num(profile, "distinct_senders_24h") or 0
    if senders >= MANY_SENDERS:
        raw.append(_hit("M2", f"近 24 小時有 {int(senders)} 個不同的人匯入"))

    inflow = _num(profile, "inflow_24h") or 0
    outflow = _num(profile, "outflow_24h") or 0

    hold = _num(profile, "avg_hold_minutes")
    if hold is not None and outflow > 0 and hold <= FAST_HOLD_MINUTES:
        raw.append(_hit("M3", f"錢匯入後平均只停留 {int(hold)} 分鐘就被轉走"))

    if inflow > 0 and outflow / inflow >= PASS_THROUGH_RATIO:
        pct = int(round(outflow / inflow * 100))
        raw.append(_hit("M4", f"近 24 小時匯入的 {_fmt_amount(inflow)} 元有 {pct}% 已轉出"))

    income = _num(profile, "declared_monthly_income")
    if income is not None and income > 0 and inflow >= income * INCOME_MULTIPLE:
        raw.append(
            _hit(
                "M5",
                f"24 小時匯入 {_fmt_amount(inflow)} 元，是申報月收入的 {_fmt_multiple(inflow / income)} 倍",
            )
        )

    first_ratio = _num(profile, "first_time_sender_ratio")
    if first_ratio is not None and senders >= FIRST_TIME_MIN_SENDERS and first_ratio >= FIRST_TIME_RATIO:
        raw.append(_hit("M6", f"匯款人中 {int(round(first_ratio * 100))}% 是第一次匯給這個帳戶"))

    atm = _num(profile, "atm_withdrawals_24h") or 0
    if atm >= ATM_WITHDRAWALS:
        raw.append(_hit("M7", f"近 24 小時 ATM 提領 {int(atm)} 次"))

    raw.sort(key=lambda t: (-t[1].weight, int(t[0][1:])))
    hits = [h for _, h in raw]
    score = min(100, sum(h.weight for h in hits))
    return MuleResult(
        account_id=str(profile.get("account_id", "")),
        declared_profile=str(profile.get("declared_profile") or "未提供"),
        score=score,
        level=mule_level_for_score(score),
        is_watchlisted=bool(is_watchlisted),
        hits=hits,
    )


def rank_payees(profiles: Iterable[Mapping[str, Any]], watchlist: Iterable[str]) -> list[MuleResult]:
    """評估所有收款帳戶，依分數由高到低排序（同分依帳號排序，結果固定）。"""
    listed = set(watchlist)
    results = [
        evaluate_payee(p, is_watchlisted=str(p.get("account_id", "")) in listed) for p in profiles
    ]
    results.sort(key=lambda r: (-r.score, r.account_id))
    return results
