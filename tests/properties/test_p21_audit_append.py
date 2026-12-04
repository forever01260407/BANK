# Feature: pre-transfer-fraud-gatekeeper, Property 21: 附加寫入保留原有內容
# Validates: Requirements 20.7
"""已有內容的檔案再寫入 N 筆，原有每行不變、總行數加 N。"""

import os
import tempfile

from hypothesis import given
from hypothesis import strategies as st

from app.audit import AuditLogger
from app.models import AuditEvent

TEXT = st.text(alphabet=st.sampled_from(list("ab 中文測試\n\t\"\\'，。0123")), max_size=20)


@st.composite
def audit_events(draw):
    return AuditEvent(
        sim_time=draw(st.one_of(st.none(), TEXT)),
        event_type=draw(TEXT),
        reasons=draw(st.one_of(st.none(), st.lists(TEXT, max_size=5))),
        user_choice=draw(st.one_of(st.none(), TEXT)),
    )


@given(st.lists(audit_events(), max_size=6), st.lists(audit_events(), max_size=6))
def test_append_preserves_existing(initial, extra):
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "audit.jsonl")
        logger = AuditLogger(path)

        for ev in initial:
            logger.write(ev)
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                before = f.read().splitlines()
        else:
            before = []

        for ev in extra:
            logger.write(ev)
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                after = f.read().splitlines()
        else:
            after = []

    assert after[: len(before)] == before
    assert len(after) == len(before) + len(extra)
