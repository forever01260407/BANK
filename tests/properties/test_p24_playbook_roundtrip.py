# Feature: pre-transfer-fraud-gatekeeper, Property 24: 劇本資料結構 JSON 往返
# Validates: Requirements 22.11
"""任意有效劇本資料結構 dump 後再 load，得到等價結構。"""

from hypothesis import given
from hypothesis import strategies as st

from app.models import SCAM_TYPES
from app.playbook import NextStepPrediction, PlaybookEntry, PlaybookLoader, PlaybookStage

TEXT = st.text(max_size=12)
TEXTS = st.lists(TEXT, max_size=3)

stages = st.builds(
    PlaybookStage,
    order=st.integers(min_value=-5, max_value=50),
    name=TEXT,
    what_happens=TEXT,
    typical_phrases=TEXTS,
    red_flags=TEXTS,
    evidence=TEXT,
)

predictions = st.builds(NextStepPrediction, when=TEXT, predict=TEXT, evidence=TEXT)

entries = st.builds(
    PlaybookEntry,
    scam_type=st.sampled_from(SCAM_TYPES),
    source_url=TEXT,
    stages=st.lists(stages, max_size=3),
    next_step_predictions=st.lists(predictions, max_size=3),
    guard_questions=TEXTS,
)


@given(st.lists(entries, max_size=3))
def test_playbook_dump_then_load_is_equivalent(playbook):
    loader = PlaybookLoader()
    text = loader.dump(playbook)
    restored = loader.loads(text)
    assert restored == playbook
    # 再輸出一次也完全相同
    assert loader.dump(restored) == text
