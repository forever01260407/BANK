"""Property 25：收款端人頭帳戶分數。

對任意收款帳戶資料：分數在 0–100、等級與門檻一致、相同輸入得到相同結果；
把「開戶天數變短」「匯款人變多」「ATM 提領變多」都不會讓分數變低。
"""

from hypothesis import given
from hypothesis import strategies as st

from app.mule_detector import MULE_LOW_MAX, MULE_MEDIUM_MAX, evaluate_payee

profiles = st.fixed_dictionaries(
    {
        "account_id": st.just("p"),
        "opened_days_ago": st.one_of(st.none(), st.integers(0, 5000)),
        "distinct_senders_24h": st.integers(0, 100),
        "inflow_24h": st.integers(0, 2_000_000),
        "outflow_24h": st.integers(0, 2_000_000),
        "avg_hold_minutes": st.one_of(st.none(), st.integers(0, 5000)),
        "first_time_sender_ratio": st.one_of(st.none(), st.floats(0, 1)),
        "declared_monthly_income": st.one_of(st.none(), st.integers(0, 500_000)),
        "atm_withdrawals_24h": st.integers(0, 50),
    }
)


@given(profiles, st.booleans())
def test_score_range_level_and_determinism(p, watchlisted):
    r = evaluate_payee(p, watchlisted)
    assert 0 <= r.score <= 100
    expected = "LOW" if r.score <= MULE_LOW_MAX else "MEDIUM" if r.score <= MULE_MEDIUM_MAX else "HIGH"
    assert r.level == expected
    assert r.to_payload() == evaluate_payee(p, watchlisted).to_payload()
    assert r.is_watchlisted is watchlisted


@given(profiles, st.integers(0, 50), st.integers(0, 50), st.integers(0, 5000))
def test_worse_signals_never_lower_score(p, more_senders, more_atm, fewer_days):
    base = evaluate_payee(p).score
    worse = dict(p)
    worse["distinct_senders_24h"] = p["distinct_senders_24h"] + more_senders
    worse["atm_withdrawals_24h"] = p["atm_withdrawals_24h"] + more_atm
    if p["opened_days_ago"] is not None:
        worse["opened_days_ago"] = max(0, p["opened_days_ago"] - fewer_days)
    assert evaluate_payee(worse).score >= base
