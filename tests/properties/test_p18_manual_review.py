# Feature: pre-transfer-fraud-gatekeeper, Property 18: 建議人工複查僅在相差兩級時出現
# Validates: Requirements 19.3, 19.9, 19.10
"""任意風險等級（含 BLOCK）與任意 0–100 模型分數，「建議人工複查」只在
風險等級 HIGH 且模型等級 LOW，或風險等級 LOW 且模型等級 HIGH 時出現。"""

from datetime import datetime

import numpy as np
from hypothesis import given
from hypothesis import strategies as st

from app.models import LEVELS, Transfer
from app.second_opinion import (
    SecondOpinionModel,
    needs_manual_review,
    score_to_level,
    second_opinion_payload,
)

TRANSFER = Transfer("T0001", "user_wang", "mentor_acc", 150000, "投資", "")
SIM_TIME = datetime(2026, 3, 15, 23, 0, 0)


class FixedBooster:
    def __init__(self, prob):
        self.prob = prob

    def predict(self, X, pred_contrib=False):
        n = len(X)
        if pred_contrib:
            return np.array([[0.3, -0.2, 0.1, 0.05, 0.0, 0.0, 0.0, 0.0]] * n)
        return np.array([self.prob] * n)


def _expected(risk_level, model_level):
    return (risk_level, model_level) in {("HIGH", "LOW"), ("LOW", "HIGH")}


@given(st.sampled_from(LEVELS), st.integers(min_value=0, max_value=100))
def test_manual_review_only_when_two_levels_apart(risk_level, model_score):
    model_level = score_to_level(model_score)
    assert needs_manual_review(risk_level, model_level) is _expected(risk_level, model_level)

    payload = second_opinion_payload(
        SecondOpinionModel(booster=FixedBooster(model_score / 100)), TRANSFER, 158000, SIM_TIME, risk_level
    )
    assert payload["available"] is True
    assert payload["score"] == model_score
    assert payload["level"] == model_level
    assert payload["needs_manual_review"] is _expected(risk_level, model_level)
    if risk_level == "BLOCK":
        assert payload["needs_manual_review"] is False
        assert payload["comparison_skipped"] is True
