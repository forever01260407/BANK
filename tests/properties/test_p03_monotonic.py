# Feature: pre-transfer-fraud-gatekeeper, Property 3: 單調性
# Validates: Requirements 7.12
"""未命中名單的基準 context，挑一項未命中的特徵改成命中、其他欄位不變，分數不降。"""

from dataclasses import replace
from datetime import datetime

from hypothesis import given
from hypothesis import strategies as st

from app.models import ScoringContext
from app.risk_scorer import RiskScorer

ENABLERS = {
    "R1": lambda c: replace(c, is_first_payee=True),
    "R2": lambda c: replace(c, designated_added_days_ago=3),
    "R5": lambda c: replace(c, sim_time=c.sim_time.replace(hour=23, minute=0)),
    "R6": lambda c: replace(c, designated_count_7d=max(c.designated_count_7d, 3)),
    "R7": lambda c: replace(c, payee_opened_days_ago=20),
    "R8": lambda c: replace(c, distinct_senders_24h=max(c.distinct_senders_24h, 14)),
    "R9": lambda c: replace(c, purpose=(c.purpose or "") + "投資"),
    "R10": lambda c: replace(c, call_on=True),
}


@st.composite
def base_contexts(draw):
    hour = draw(st.integers(min_value=6, max_value=22))  # 非深夜，讓 R5 預設未命中
    return ScoringContext(
        is_first_payee=draw(st.booleans()),
        designated_added_days_ago=draw(st.one_of(st.none(), st.integers(min_value=0, max_value=60))),
        designated_count_7d=draw(st.integers(min_value=0, max_value=6)),
        median_90d=draw(st.integers(min_value=1, max_value=50000)),
        balance=draw(st.integers(min_value=0, max_value=500000)),
        amount=draw(st.integers(min_value=1, max_value=500000)),
        purpose=draw(st.sampled_from(["房租", "網拍", "飲料", ""])),
        payee_opened_days_ago=draw(st.one_of(st.none(), st.integers(min_value=0, max_value=1000))),
        distinct_senders_24h=draw(st.integers(min_value=0, max_value=30)),
        is_watchlisted=False,
        sim_time=datetime(2026, 3, 15, hour, 0, 0),
        call_on=draw(st.booleans()),
    )


@given(base_contexts(), st.sampled_from(sorted(ENABLERS.keys())))
def test_enabling_one_feature_does_not_lower_score(ctx, rule):
    scorer = RiskScorer()
    before = scorer.score(ctx).score
    after = scorer.score(ENABLERS[rule](ctx)).score
    assert after >= before
