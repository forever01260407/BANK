# Feature: pre-transfer-fraud-gatekeeper, Property 7: 分析結果 JSON 往返
# Validates: Requirements 11.11
"""任意有效 LLMAnalysis 序列化為 JSON 再 parse_analysis + normalize，得到等價結果。"""

import json
from dataclasses import asdict

from hypothesis import given
from hypothesis import strategies as st

from app.conversation import analysis_to_json, normalize, parse_analysis
from app.models import SCAM_TYPES, LLMAnalysis

TEXT = st.text(max_size=40)

valid_analyses = st.builds(
    LLMAnalysis,
    reply=TEXT,
    scam_type=st.sampled_from(SCAM_TYPES),
    stage=TEXT,
    guessed_next_step=TEXT,
    red_flags=st.lists(TEXT, max_size=4),
    confidence=st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
)


@given(valid_analyses)
def test_analysis_json_roundtrip(analysis):
    raw = analysis_to_json(analysis)
    assert json.loads(raw) == asdict(analysis)
    parsed = parse_analysis(raw)
    assert parsed is not None
    assert normalize(parsed) == analysis
