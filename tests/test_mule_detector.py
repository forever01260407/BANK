"""收款端人頭帳戶偵測的單元測試。

- 每條規則 M1–M7 在門檻上命中、門檻外不命中。
- 合成資料的預期：B、D 的收款帳戶與 acct_0381 是疑似人頭帳戶；C 的收款帳戶列入觀察；
  多人匯入的早餐店、剛開戶的上班族、A 的房東都是正常（單一訊號不足以判定）。
- 缺值不會讓偵測出錯。
"""

import os

from app.data_store import DataStore
from app.mule_detector import (
    MULE_RULES,
    RECOMMEND_NONE,
    RECOMMEND_REVIEW,
    RECOMMEND_WATCH,
    RECOMMEND_WATCHLISTED,
    evaluate_payee,
    rank_payees,
)

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

# 不命中任何規則的乾淨帳戶
CLEAN = {
    "account_id": "clean",
    "declared_profile": "上班族",
    "opened_days_ago": 800,
    "distinct_senders_24h": 1,
    "inflow_24h": 10000,
    "outflow_24h": 1000,
    "avg_hold_minutes": None,
    "first_time_sender_ratio": 0.0,
    "declared_monthly_income": 50000,
    "atm_withdrawals_24h": 0,
}


def _codes(profile, watchlisted=False):
    return [h.code for h in evaluate_payee(profile, watchlisted).hits]


def _with(**changes):
    return {**CLEAN, **changes}


def test_clean_profile_scores_zero():
    r = evaluate_payee(CLEAN)
    assert r.score == 0
    assert r.level == "LOW"
    assert r.level_label == "正常"
    assert r.recommendation == RECOMMEND_NONE
    assert r.hits == []


def test_m1_new_account_threshold():
    assert "M1" in _codes(_with(opened_days_ago=30))
    assert "M1" not in _codes(_with(opened_days_ago=31))


def test_m2_many_senders_threshold():
    assert "M2" in _codes(_with(distinct_senders_24h=10))
    assert "M2" not in _codes(_with(distinct_senders_24h=9))


def test_m3_fast_pass_through_needs_outflow():
    assert "M3" in _codes(_with(avg_hold_minutes=30))
    assert "M3" not in _codes(_with(avg_hold_minutes=31))
    assert "M3" not in _codes(_with(avg_hold_minutes=5, outflow_24h=0))


def test_m4_outflow_ratio_threshold():
    assert "M4" in _codes(_with(inflow_24h=10000, outflow_24h=9000))
    assert "M4" not in _codes(_with(inflow_24h=10000, outflow_24h=8999))
    assert "M4" not in _codes(_with(inflow_24h=0, outflow_24h=0))


def test_m5_inflow_vs_declared_income():
    assert "M5" in _codes(_with(inflow_24h=250000, outflow_24h=0, declared_monthly_income=50000))
    assert "M5" not in _codes(_with(inflow_24h=249999, outflow_24h=0, declared_monthly_income=50000))
    # 未申報收入時不判斷這一條（避免除以 0，也不把「沒資料」當成異常）
    assert "M5" not in _codes(_with(inflow_24h=999999, outflow_24h=0, declared_monthly_income=0))


def test_m6_first_time_senders_needs_two_senders():
    assert "M6" in _codes(_with(distinct_senders_24h=2, first_time_sender_ratio=0.8))
    assert "M6" not in _codes(_with(distinct_senders_24h=2, first_time_sender_ratio=0.79))
    assert "M6" not in _codes(_with(distinct_senders_24h=1, first_time_sender_ratio=1.0))


def test_m7_atm_withdrawals_threshold():
    assert "M7" in _codes(_with(atm_withdrawals_24h=5))
    assert "M7" not in _codes(_with(atm_withdrawals_24h=4))


def test_score_capped_and_hits_sorted_by_weight():
    worst = {
        "account_id": "worst",
        "opened_days_ago": 1,
        "distinct_senders_24h": 50,
        "inflow_24h": 1000000,
        "outflow_24h": 1000000,
        "avg_hold_minutes": 1,
        "first_time_sender_ratio": 1.0,
        "declared_monthly_income": 10000,
        "atm_withdrawals_24h": 20,
    }
    r = evaluate_payee(worst)
    assert sum(w for _, w in MULE_RULES.values()) > 100
    assert r.score == 100
    assert r.level == "HIGH"
    assert [h.code for h in r.hits][0] == "M3"
    weights = [h.weight for h in r.hits]
    assert weights == sorted(weights, reverse=True)
    assert all(h.reason for h in r.hits)


def test_missing_fields_do_not_crash():
    r = evaluate_payee({"account_id": "x", "avg_hold_minutes": "壞掉的值", "inflow_24h": None})
    assert r.score == 0
    assert r.declared_profile == "未提供"


def test_recommendations():
    high = _with(opened_days_ago=10, avg_hold_minutes=5, outflow_24h=10000, atm_withdrawals_24h=9)
    assert evaluate_payee(high).recommendation == RECOMMEND_REVIEW
    assert evaluate_payee(high).needs_review is True
    assert evaluate_payee(high, is_watchlisted=True).recommendation == RECOMMEND_WATCHLISTED
    assert evaluate_payee(high, is_watchlisted=True).needs_review is False
    medium = _with(distinct_senders_24h=12, first_time_sender_ratio=1.0, outflow_24h=9500)
    assert evaluate_payee(medium).level == "MEDIUM"
    assert evaluate_payee(medium).recommendation == RECOMMEND_WATCH


def test_synthetic_data_expectations():
    store = DataStore(DATA_DIR)
    ranked = {r.account_id: r for r in rank_payees(store.payee_profiles(), store.watchlist)}

    # B 的收款帳戶：還不在警示名單上，但從收款端看已是疑似人頭帳戶
    assert ranked["mentor_acc"].level == "HIGH"
    assert ranked["mentor_acc"].needs_review is True
    # D 的收款帳戶：已列警示
    assert ranked["scam_landlord"].level == "HIGH"
    assert ranked["scam_landlord"].recommendation == RECOMMEND_WATCHLISTED
    # 只在後台出現的典型人頭帳戶
    assert ranked["acct_0381"].score == 100
    assert ranked["acct_0381"].needs_review is True
    # C 的收款帳戶：觀察
    assert ranked["seller_777"].level == "MEDIUM"
    # 單一訊號不足以判定：不誤判正常帳戶
    assert ranked["landlord_001"].level == "LOW"
    assert ranked["shop_0912"].level == "LOW"  # 多人匯入的早餐店
    assert ranked["shop_0912"].hits[0].code == "M2"
    assert ranked["acct_2207"].level == "LOW"  # 剛開戶的上班族
    assert ranked["acct_2207"].hits[0].code == "M1"


def test_rank_is_sorted_and_deterministic():
    store = DataStore(DATA_DIR)
    a = rank_payees(store.payee_profiles(), store.watchlist)
    b = rank_payees(store.payee_profiles(), store.watchlist)
    assert [r.to_payload() for r in a] == [r.to_payload() for r in b]
    assert [r.score for r in a] == sorted((r.score for r in a), reverse=True)
    assert a[0].account_id == "acct_0381"
