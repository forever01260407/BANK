"""評分效能冒煙測試（任務 17.4；需求 7.9）：四筆情境各評分一次，每次都在 1 秒內完成。"""

import os
import time

import pytest

from app.data_store import DataStore
from app.risk_scorer import RiskScorer
from app.scenarios import SCENARIOS

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
STORE = DataStore(DATA_DIR)


@pytest.mark.parametrize("scenario_id", ["A", "B", "C", "D"])
def test_scoring_under_one_second(scenario_id):
    s = SCENARIOS[scenario_id]
    start = time.perf_counter()
    ctx = STORE.build_scoring_context(
        s["user_id"], s["to_account"], s["amount"], s["purpose"], s["sim_time"], s["call_on"]
    )
    result = RiskScorer().score(ctx)
    elapsed = time.perf_counter() - start
    assert result.level in ("LOW", "MEDIUM", "HIGH", "BLOCK")
    assert elapsed < 1.0
