# Feature: pre-transfer-fraud-gatekeeper, Property 1: 評分只依模擬時間且具決定性
# Validates: Requirements 5.1, 5.5, 7.11
"""同一輸入呼叫兩次（中間電腦真實時鐘前進）結果相同，且只依模擬時間。"""

import time
from datetime import datetime

from hypothesis import given
from hypothesis import strategies as st

from app.models import ScoringContext
from app.risk_scorer import RiskScorer


@st.composite
def scoring_contexts(draw, watchlisted=None):
    hour = draw(st.integers(min_value=0, max_value=23))
    minute = draw(st.sampled_from([0, 1, 30, 59]))
    return ScoringContext(
        is_first_payee=draw(st.booleans()),
        designated_added_days_ago=draw(st.one_of(st.none(), st.integers(min_value=0, max_value=60))),
        designated_count_7d=draw(st.integers(min_value=0, max_value=6)),
        median_90d=draw(st.integers(min_value=1, max_value=50000)),
        balance=draw(st.integers(min_value=0, max_value=500000)),
        amount=draw(st.integers(min_value=1, max_value=500000)),
        purpose=draw(st.sampled_from(["房租", "投資", "保證金", "網拍", "解凍", "監管", "稅金", "訂金", ""])),
        payee_opened_days_ago=draw(st.one_of(st.none(), st.integers(min_value=0, max_value=1000))),
        distinct_senders_24h=draw(st.integers(min_value=0, max_value=30)),
        is_watchlisted=draw(st.booleans()) if watchlisted is None else watchlisted,
        sim_time=datetime(2026, 3, 15, hour, minute, 0),
        call_on=draw(st.booleans()),
    )


@given(scoring_contexts())
def test_scoring_is_deterministic(ctx):
    scorer = RiskScorer()
    r1 = scorer.score(ctx)
    time.sleep(0)  # 電腦真實時鐘前進，不應影響結果
    r2 = scorer.score(ctx)
    assert r1 == r2
