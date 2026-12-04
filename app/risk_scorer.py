"""風險評分器（需求 7、design.md 規則表 R1–R10）。

純函式式元件：只讀 ScoringContext，不讀真實時鐘、不做 I/O。
對相同輸入必定得到相同輸出（需求 7.11）。
"""

from __future__ import annotations

from collections import namedtuple

from app.models import RiskResult, ScoringContext

# 分數門檻（需求 7.8）
LOW_MAX = 29
MEDIUM_MAX = 59

# 用途關鍵字（需求 7.2）；依序比對，取第一個命中的關鍵字
PURPOSE_KEYWORDS = ["投資", "保證金", "解凍", "監管", "稅金"]

# 一條命中規則：規則代碼、權重、繁體中文理由
RuleHit = namedtuple("RuleHit", ["code", "weight", "reason"])

WATCHLIST_REASON = "收款帳號命中警示帳戶名單"

# 規則代碼的繁體中文名稱（後台面板顯示用，design.md 規則表的「特徵」欄）
WATCHLIST_RULE = "名單"
RULE_NAMES: dict[str, str] = {
    WATCHLIST_RULE: "命中警示帳戶名單",
    "R1": "第一次轉給此收款人",
    "R2": "近期新增的約定帳戶",
    "R3": "金額是平常的多倍",
    "R4": "轉帳後餘額幾乎歸零",
    "R5": "深夜交易",
    "R6": "短時間多個新約定帳戶",
    "R7": "收款帳戶開戶天數短",
    "R8": "近 24 小時多人匯入",
    "R9": "用途關鍵字",
    "R10": "通話中",
}

# 等級的繁體中文標示（後台面板顯示用）
LEVEL_LABELS: dict[str, str] = {
    "LOW": "低風險",
    "MEDIUM": "中風險",
    "HIGH": "高風險",
    "BLOCK": "直接擋下",
}


def level_for_score(score: int) -> str:
    """依分數門檻換算 LOW／MEDIUM／HIGH（需求 7.8；模型第二意見共用同一組門檻，需求 19.7）。"""
    if score <= LOW_MAX:
        return "LOW"
    if score <= MEDIUM_MAX:
        return "MEDIUM"
    return "HIGH"


def _fmt_amount(n: int) -> str:
    """金額加千分位。"""
    return f"{n:,}"


def _fmt_ratio(r: float) -> str:
    if abs(r - round(r)) < 1e-9:
        return str(int(round(r)))
    return f"{r:.1f}"


def _ratio_weight(ctx: ScoringContext) -> tuple[int, float]:
    """R3：金額相對 90 天中位數的倍數分級（≥10→25、≥5→15、≥3→8）。"""
    if ctx.median_90d and ctx.median_90d > 0:
        ratio = ctx.amount / ctx.median_90d
        if ratio >= 10:
            return 25, ratio
        if ratio >= 5:
            return 15, ratio
        if ratio >= 3:
            return 8, ratio
    return 0, 0.0


class RiskScorer:
    def evaluate(self, ctx: ScoringContext) -> list[RuleHit]:
        """逐條判斷規則，回傳命中規則（依貢獻由高到低、同分依規則代碼排序）。

        不含警示帳戶名單；名單處理在 score() 中。
        """
        # (order, code, weight, reason)
        raw: list[tuple[int, str, int, str]] = []

        if ctx.is_first_payee:
            raw.append((1, "R1", 15, "這是你第一次轉帳給這個收款人"))

        if ctx.designated_added_days_ago is not None and ctx.designated_added_days_ago <= 7:
            raw.append(
                (2, "R2", 20, f"這個收款帳戶是 {ctx.designated_added_days_ago} 天前才新增的約定帳戶")
            )

        rw, ratio = _ratio_weight(ctx)
        if rw:
            raw.append((3, "R3", rw, f"轉帳金額是你過去 90 天平常金額的 {_fmt_ratio(ratio)} 倍"))

        if ctx.balance > 0 and (ctx.balance - ctx.amount) <= ctx.balance * 0.1:
            rem = ctx.balance - ctx.amount
            raw.append((4, "R4", 20, f"轉帳後帳戶餘額幾乎歸零（只剩 {_fmt_amount(rem)} 元）"))

        if ctx.sim_time is not None:
            h = ctx.sim_time.hour
            if h >= 23 or h < 6:
                raw.append((5, "R5", 10, f"這是深夜 {ctx.sim_time.strftime('%H:%M')} 的轉帳"))

        if ctx.designated_count_7d >= 3:
            raw.append((6, "R6", 10, f"你近期短時間內新增了 {ctx.designated_count_7d} 個約定帳戶"))

        if ctx.payee_opened_days_ago is not None and ctx.payee_opened_days_ago <= 30:
            raw.append((7, "R7", 15, f"收款帳戶開戶僅 {ctx.payee_opened_days_ago} 天"))

        if ctx.distinct_senders_24h >= 10:
            raw.append(
                (8, "R8", 20, f"這個收款帳戶近 24 小時有 {ctx.distinct_senders_24h} 個不同的人匯入")
            )

        kw = next((k for k in PURPOSE_KEYWORDS if k in (ctx.purpose or "")), None)
        if kw:
            raw.append((9, "R9", 15, f"用途欄出現『{kw}』"))

        if ctx.call_on:
            raw.append((10, "R10", 15, "你目前可能正在通話中"))

        raw.sort(key=lambda t: (-t[2], t[0]))
        return [RuleHit(code=c, weight=w, reason=r) for (_, c, w, r) in raw]

    def score(self, ctx: ScoringContext) -> RiskResult:
        hits = self.evaluate(ctx)
        total = sum(h.weight for h in hits)
        score = min(100, total)
        hit_rules = [h.code for h in hits]
        rule_reasons = [h.reason for h in hits]

        if ctx.is_watchlisted:
            # 命中警示帳戶名單直接 BLOCK，不走分數門檻；
            # 理由第一條固定為名單命中，分數仍照規則計算供後台參考。
            reasons = [WATCHLIST_REASON] + rule_reasons
            return RiskResult(score=score, level="BLOCK", reasons=reasons, hit_rules=hit_rules)

        if score <= LOW_MAX:
            level = "LOW"
        elif score <= MEDIUM_MAX:
            level = "MEDIUM"
        else:
            level = "HIGH"

        return RiskResult(score=score, level=level, reasons=rule_reasons, hit_rules=hit_rules)
