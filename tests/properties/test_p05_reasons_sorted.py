# Feature: pre-transfer-fraud-gatekeeper, Property 5: 理由依貢獻排序
# Validates: Requirements 7.5
"""把 hit_rules 對應回權重，序列非遞增。"""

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
def test_reasons_sorted_by_weight(ctx):
    hits = RiskScorer().evaluate(ctx)
    weights = [h.weight for h in hits]
    assert all(weights[i] >= weights[i + 1] for i in range(len(weights) - 1))
