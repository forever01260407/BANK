"""四筆情境的評分單元測試（任務 3.2）。四筆情境的驗收基準，不標為選做。"""

import os

import pytest

from app.data_store import DataStore
from app.risk_scorer import RiskScorer
from app.scenarios import SCENARIOS

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


@pytest.fixture(scope="module")
def store():
    return DataStore(DATA_DIR)


@pytest.fixture(scope="module")
def scorer():
    return RiskScorer()


def _ctx(store, sid):
    s = SCENARIOS[sid]
    return store.build_scoring_context(
        s["user_id"], s["to_account"], s["amount"], s["purpose"], s["sim_time"], s["call_on"]
    )


def test_scenario_a_low_no_reasons(store, scorer):
    r = scorer.score(_ctx(store, "A"))
    assert r.level == "LOW"
    assert r.score == 0
    assert r.reasons == []


def test_scenario_b_high_with_reasons(store, scorer):
    r = scorer.score(_ctx(store, "B"))
    assert r.level == "HIGH"
    assert r.score == 100
    assert "50 倍" in r.reasons[0]
    joined = "\n".join(r.reasons)
    assert "餘額幾乎歸零（只剩 8,000 元）" in joined
    assert "50 倍" in joined
    assert "開戶僅 20 天" in joined


def test_scenario_c_medium_exactly_two_reasons(store, scorer):
    r = scorer.score(_ctx(store, "C"))
    assert r.level == "MEDIUM"
    assert r.score == 35
    assert len(r.reasons) == 2
    joined = "\n".join(r.reasons)
    assert "第一次轉帳給這個收款人" in joined
    assert "這個收款帳戶近 24 小時有 14 個不同的人匯入" in joined


def test_scenario_d_block(store, scorer):
    r = scorer.score(_ctx(store, "D"))
    assert r.level == "BLOCK"
    assert "收款帳號命中警示帳戶名單" in r.reasons[0]
