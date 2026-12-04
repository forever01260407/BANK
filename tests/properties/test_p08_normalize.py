# Feature: pre-transfer-fraud-gatekeeper, Property 8: 正規化合法且冪等
# Validates: Requirements 11.10, 11.12, 11.16, 12.13
"""任意 scam_type 字串與任意浮點數 confidence，正規化後合法，再正規化一次不變。"""

import json

from hypothesis import given
from hypothesis import strategies as st

from app.conversation import normalize, parse_analysis
from app.models import SCAM_TYPES, LLMAnalysis

TEXT = st.text(max_size=20)
SCAM_TYPE_ANY = st.one_of(st.sampled_from(SCAM_TYPES), st.text(max_size=8))
CONFIDENCE_ANY = st.one_of(
    st.sampled_from([0.0, 1.0, -0.0, -1.0, 1.7, -0.3, 1e9, -1e9]),
    st.floats(allow_nan=True, allow_infinity=True),
)


def _check(result):
    assert result.scam_type in SCAM_TYPES
    assert 0.0 <= result.confidence <= 1.0
    again = normalize(result)
    assert again == result


@given(TEXT, SCAM_TYPE_ANY, TEXT, TEXT, st.lists(TEXT, max_size=3), CONFIDENCE_ANY)
def test_normalize_valid_and_idempotent(reply, scam_type, stage, guess, flags, confidence):
    analysis = LLMAnalysis(
        reply=reply,
        scam_type=scam_type,
        stage=stage,
        guessed_next_step=guess,
        red_flags=flags,
        confidence=confidence,
    )
    result = normalize(analysis)
    _check(result)
    # 合法的 scam_type 保留原值，越界的改為「不確定」
    if scam_type in SCAM_TYPES:
        assert result.scam_type == scam_type
    else:
        assert result.scam_type == "不確定"
    # reply 照常保留（需求 11.10、11.12）
    assert result.reply == reply


@given(TEXT, SCAM_TYPE_ANY, CONFIDENCE_ANY)
def test_normalize_after_parsing_json(reply, scam_type, confidence):
    raw = json.dumps(
        {
            "reply": reply,
            "scam_type": scam_type,
            "stage": "",
            "guessed_next_step": "",
            "red_flags": [],
            "confidence": confidence,
        },
        ensure_ascii=False,
    )
    parsed = parse_analysis(raw)
    assert parsed is not None
    _check(normalize(parsed))
