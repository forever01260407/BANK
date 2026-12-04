# Feature: pre-transfer-fraud-gatekeeper, Property 4: 命中名單恆為 BLOCK
# Validates: Requirements 4.2, 7.7, 7.13
"""收款帳號在名單上時，任意改變其他欄位，level 都是 BLOCK。"""

from datetime import datetime

from hypothesis import given
from hypothesis import strategies as st

from app.models import ScoringContext
from app.risk_scorer import RiskScorer


@st.composite
def watchlisted_contexts(draw):
    hour = draw(st.integers(min_value=0, max_value=23))
    return ScoringContext(
        is_first_payee=draw(st.booleans()),
        designated_added_days_ago=draw(st.one_of(st.none(), st.integers(min_value=0, max_value=60))),
        designated_count_7d=draw(st.integers(min_value=0, max_value=6)),
        median_90d=draw(st.integers(min_value=1, max_value=50000)),
        balance=draw(st.integers(min_value=0, max_value=500000)),
        amount=draw(st.integers(min_value=1, max_value=500000)),
        purpose=draw(st.sampled_from(["房租", "投資", "保證金", "網拍", ""])),
        payee_opened_days_ago=draw(st.one_of(st.none(), st.integers(min_value=0, max_value=1000))),
        distinct_senders_24h=draw(st.integers(min_value=0, max_value=30)),
        is_watchlisted=True,
        sim_time=datetime(2026, 3, 15, hour, 0, 0),
        call_on=draw(st.booleans()),
    )


@given(watchlisted_contexts())
def test_watchlist_always_block(ctx):
    assert RiskScorer().score(ctx).level == "BLOCK"
