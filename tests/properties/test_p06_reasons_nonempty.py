# Feature: pre-transfer-fraud-gatekeeper, Property 6: 中高風險至少一條理由
# Validates: Requirements 7.6
"""level 為 MEDIUM 或 HIGH 時 reasons 至少一條。"""

from datetime import datetime

from hypothesis import given
from hypothesis import strategies as st

from app.models import ScoringContext
from app.risk_scorer import RiskScorer


@st.composite
def non_watchlisted_contexts(draw):
    hour = draw(st.integers(min_value=0, max_value=23))
    return ScoringContext(
        is_first_payee=draw(st.booleans()),
        designated_added_days_ago=draw(st.one_of(st.none(), st.integers(min_value=0, max_value=60))),
        designated_count_7d=draw(st.integers(min_value=0, max_value=6)),
        median_90d=draw(st.integers(min_value=1, max_value=50000)),
        balance=draw(st.integers(min_value=0, max_value=500000)),
        amount=draw(st.integers(min_value=1, max_value=500000)),
        purpose=draw(st.sampled_from(["房租", "投資", "保證金", "網拍", "稅金", ""])),
        payee_opened_days_ago=draw(st.one_of(st.none(), st.integers(min_value=0, max_value=1000))),
        distinct_senders_24h=draw(st.integers(min_value=0, max_value=30)),
        is_watchlisted=False,
        sim_time=datetime(2026, 3, 15, hour, 0, 0),
        call_on=draw(st.booleans()),
    )


@given(non_watchlisted_contexts())
def test_medium_high_has_reason(ctx):
    r = RiskScorer().score(ctx)
    if r.level in ("MEDIUM", "HIGH"):
        assert len(r.reasons) >= 1
