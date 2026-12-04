"""模型第二意見的單元測試（任務 14.4；需求 19.3、19.4、19.5、19.8）。

不需要 models/second_opinion.txt 與 PaySim 資料：
- 大部分測試用假的 booster（有 predict(X, pred_contrib=...) 即可）；
- 一個測試在記憶體裡用合成陣列訓練很小的 LightGBM 模型（環境沒有 LightGBM 時略過）。
"""

import math
import os
from datetime import datetime

import numpy as np
import pytest

from app.models import Transfer
from app.second_opinion import (
    BLOCK_SKIP_NOTE,
    DEMO_TYPE,
    FEATURE_LABELS,
    FEATURES,
    MANUAL_REVIEW_LABEL,
    STATUS_FAILED,
    STATUS_LOADED,
    STATUS_NOT_LOADED,
    TYPE_CODES,
    UNAVAILABLE_MESSAGE,
    SecondOpinionModel,
    feature_row,
    needs_manual_review,
    score_to_level,
    second_opinion_payload,
)

B_TIME = datetime(2026, 3, 15, 23, 0, 0)


def _transfer_b():
    return Transfer("T0001", "user_wang", "mentor_acc", 150000, "投資", "")


class StubBooster:
    """假的 LightGBM Booster：固定回傳機率與各特徵貢獻（最後一欄是 bias）。"""

    def __init__(self, prob, contrib=None, fail=False):
        self.prob = prob
        self.contrib = list(contrib) if contrib is not None else [0.1, 0.5, -0.9, 0.3, 0.05, 0.0, 0.0]
        self.fail = fail
        self.calls = []

    def predict(self, X, pred_contrib=False):
        self.calls.append((np.asarray(X).copy(), pred_contrib))
        if self.fail:
            raise RuntimeError("推論壞掉了")
        n = len(X)
        if pred_contrib:
            return np.array([self.contrib + [-2.0]] * n)
        return np.array([self.prob] * n)


# --- 模型缺失 -------------------------------------------------------------------


def test_missing_model_file_returns_none_and_not_loaded_state(tmp_path):
    model = SecondOpinionModel(model_path=str(tmp_path / "nope.txt"))
    assert model.available() is False
    assert model.status == STATUS_NOT_LOADED
    assert "nope.txt" in model.detail
    assert STATUS_NOT_LOADED in model.label()
    assert model.predict(_transfer_b(), 158000, B_TIME, "HIGH") is None

    payload = second_opinion_payload(model, _transfer_b(), 158000, B_TIME, "HIGH")
    assert payload["available"] is False
    assert payload["status"] == STATUS_NOT_LOADED
    assert payload["message"] == UNAVAILABLE_MESSAGE
    assert payload["needs_manual_review"] is False
    assert payload["top_features"] == []


def test_corrupt_model_file_does_not_raise(tmp_path):
    bad = tmp_path / "second_opinion.txt"
    bad.write_text("這不是 LightGBM 模型檔", encoding="utf-8")
    model = SecondOpinionModel(model_path=str(bad))
    assert model.available() is False
    assert model.predict(_transfer_b(), 158000, B_TIME) is None


def test_model_path_from_env(monkeypatch, tmp_path):
    target = str(tmp_path / "env_model.txt")
    monkeypatch.setenv("SECOND_OPINION_MODEL_PATH", target)
    model = SecondOpinionModel()
    assert model.model_path == target
    assert model.available() is False


def test_no_model_payload_when_model_is_none():
    payload = second_opinion_payload(None, _transfer_b(), 158000, B_TIME, "HIGH")
    assert payload["available"] is False
    assert payload["message"] == UNAVAILABLE_MESSAGE


# --- 特徵對應 -------------------------------------------------------------------


def test_only_paysim_features_are_used():
    assert list(FEATURES) == [
        "type_code",
        "amount",
        "oldbalanceOrg",
        "newbalanceOrig",
        "hour",
        "oldbalanceDest",
        "newbalanceDest",
    ]
    banned = ("call", "payee", "first", "purpose", "designated", "senders", "watchlist")
    for name in FEATURES:
        assert not any(word in name.lower() for word in banned)
        assert FEATURE_LABELS[name]  # 每個特徵都有中文名稱


def test_feature_row_maps_demo_transfer_to_paysim():
    row = feature_row(150000, 158000, B_TIME)
    assert len(row) == len(FEATURES)
    assert row[0] == TYPE_CODES[DEMO_TYPE] == TYPE_CODES["TRANSFER"]
    assert row[1] == 150000.0
    assert row[2] == 158000.0
    assert row[3] == 8000.0
    assert row[4] == 23.0
    assert math.isnan(row[5]) and math.isnan(row[6])
    # 轉帳後餘額不會是負數
    assert feature_row(5000, 1000, B_TIME)[3] == 0.0


def test_predict_sends_paysim_row_to_booster():
    stub = StubBooster(0.5)
    SecondOpinionModel(booster=stub).predict(_transfer_b(), 158000, B_TIME, "HIGH")
    x, _ = stub.calls[0]
    assert x.shape == (1, len(FEATURES))
    assert x[0, 1] == 150000.0 and x[0, 4] == 23.0


# --- 分數、等級與前 3 特徵 ------------------------------------------------------


def test_score_level_and_top3_features():
    stub = StubBooster(0.734)
    model = SecondOpinionModel(booster=stub)
    assert model.status == STATUS_LOADED
    op = model.predict(_transfer_b(), 158000, B_TIME, "HIGH")
    assert op.score == 73
    assert op.level == "HIGH"
    # 依貢獻絕對值排序：轉帳前餘額(-0.9)、轉帳金額(0.5)、轉帳後餘額(0.3)
    assert [name for name, _ in op.top_features] == ["轉帳前餘額", "轉帳金額", "轉帳後餘額"]
    assert op.top_features[0][1] == -0.9
    assert op.needs_manual_review is False


@pytest.mark.parametrize(
    "score,level",
    [(0, "LOW"), (29, "LOW"), (30, "MEDIUM"), (59, "MEDIUM"), (60, "HIGH"), (100, "HIGH")],
)
def test_model_level_uses_same_thresholds_as_rules(score, level):
    assert score_to_level(score) == level
    op = SecondOpinionModel(booster=StubBooster(score / 100)).predict(_transfer_b(), 158000, B_TIME)
    assert op.score == score
    assert op.level == level


def test_probability_out_of_range_is_clamped():
    assert SecondOpinionModel(booster=StubBooster(1.7)).predict(_transfer_b(), 1, B_TIME).score == 100
    assert SecondOpinionModel(booster=StubBooster(-0.2)).predict(_transfer_b(), 1, B_TIME).score == 0


def test_inference_failure_returns_none_and_payload_says_unavailable():
    model = SecondOpinionModel(booster=StubBooster(0.5, fail=True))
    assert model.predict(_transfer_b(), 158000, B_TIME, "HIGH") is None
    payload = second_opinion_payload(model, _transfer_b(), 158000, B_TIME, "HIGH")
    assert payload["available"] is False
    assert payload["status"] == STATUS_FAILED
    assert payload["message"] == UNAVAILABLE_MESSAGE


def test_nan_probability_is_a_failure():
    model = SecondOpinionModel(booster=StubBooster(float("nan")))
    assert model.predict(_transfer_b(), 158000, B_TIME) is None


# --- 建議人工複查：相同、相差一級、相差兩級 ----------------------------------------


@pytest.mark.parametrize(
    "risk_level,prob,expected",
    [
        ("HIGH", 0.80, False),  # 相同
        ("LOW", 0.10, False),  # 相同
        ("HIGH", 0.45, False),  # 相差一級
        ("LOW", 0.45, False),  # 相差一級
        ("MEDIUM", 0.90, False),  # 相差一級
        ("HIGH", 0.10, True),  # 相差兩級
        ("LOW", 0.90, True),  # 相差兩級
        ("BLOCK", 0.05, False),  # BLOCK 略過比較
        ("BLOCK", 0.95, False),
    ],
)
def test_manual_review_only_when_two_levels_apart(risk_level, prob, expected):
    payload = second_opinion_payload(
        SecondOpinionModel(booster=StubBooster(prob)), _transfer_b(), 158000, B_TIME, risk_level
    )
    assert payload["available"] is True
    assert payload["needs_manual_review"] is expected
    assert payload["manual_review_label"] == (MANUAL_REVIEW_LABEL if expected else None)
    if risk_level == "BLOCK":
        assert payload["comparison_skipped"] is True
        assert payload["comparison_note"] == BLOCK_SKIP_NOTE
    assert len(payload["top_features"]) == 3
    assert all(set(f) == {"name", "contribution"} for f in payload["top_features"])


def test_needs_manual_review_truth_table():
    assert needs_manual_review("HIGH", "LOW") is True
    assert needs_manual_review("LOW", "HIGH") is True
    for a in ("LOW", "MEDIUM", "HIGH"):
        assert needs_manual_review("BLOCK", a) is False
        assert needs_manual_review(a, a) is False
    assert needs_manual_review(None, "LOW") is False


# --- 記憶體內訓練的小型 LightGBM 模型 --------------------------------------------


def _lightgbm_or_skip():
    try:
        import lightgbm  # noqa: F401
    except Exception as exc:  # 沒有安裝或 DLL 載入失敗
        pytest.skip(f"LightGBM 無法使用：{exc}")
    import lightgbm

    return lightgbm


def test_tiny_lightgbm_model_trained_in_memory(tmp_path):
    lgb = _lightgbm_or_skip()
    rng = np.random.default_rng(7)
    n = 400
    amount = rng.uniform(100, 200000, n)
    before = rng.uniform(1000, 300000, n)
    after = np.maximum(0.0, before - amount)
    hour = rng.integers(0, 24, n).astype(float)
    type_code = rng.integers(0, len(TYPE_CODES), n).astype(float)
    nan = np.full(n, np.nan)
    X = np.column_stack([type_code, amount, before, after, hour, nan, nan])
    y = ((after < before * 0.1) & (hour >= 22)).astype(int)
    y[:5] = 1  # 確保兩類都有
    params = {
        "objective": "binary",
        "num_leaves": 4,
        "min_data_in_leaf": 5,
        "learning_rate": 0.3,
        "seed": 7,
        "deterministic": True,
        "force_row_wise": True,
        "verbose": -1,
    }
    booster = lgb.train(params, lgb.Dataset(X, label=y, feature_name=list(FEATURES)), num_boost_round=10)
    path = tmp_path / "second_opinion.txt"
    booster.save_model(str(path))

    model = SecondOpinionModel(model_path=str(path))
    assert model.available(), model.detail
    op = model.predict(_transfer_b(), 158000, B_TIME, "HIGH")
    assert op is not None
    assert isinstance(op.score, int) and 0 <= op.score <= 100
    assert op.level in ("LOW", "MEDIUM", "HIGH")
    assert len(op.top_features) == 3
    assert all(name in FEATURE_LABELS.values() for name, _ in op.top_features)
    # 同一筆輸入兩次結果相同
    assert model.predict(_transfer_b(), 158000, B_TIME, "HIGH") == op


def test_model_with_wrong_feature_names_is_not_loaded(tmp_path):
    lgb = _lightgbm_or_skip()
    rng = np.random.default_rng(1)
    X = rng.uniform(0, 1, (200, 2))
    y = (X[:, 0] > 0.5).astype(int)
    params = {"objective": "binary", "min_data_in_leaf": 5, "verbose": -1, "seed": 1}
    booster = lgb.train(params, lgb.Dataset(X, label=y, feature_name=["a", "b"]), num_boost_round=3)
    path = tmp_path / "other.txt"
    booster.save_model(str(path))
    model = SecondOpinionModel(model_path=str(path))
    assert model.available() is False
    assert "特徵" in model.detail
    assert os.path.exists(path)
