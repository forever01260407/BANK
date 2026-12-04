# Feature: pre-transfer-fraud-gatekeeper, Property 20: 每行稽核可單獨解析
# Validates: Requirements 20.6
"""寫入任意事件序列（含換行、引號等特殊字元）後，每一行都能單獨 json.loads。"""

import json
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
        matched_line_ids=draw(st.one_of(st.none(), st.lists(TEXT, max_size=4))),
    )


@given(st.lists(audit_events(), max_size=8))
def test_each_line_parses(events):
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "audit.jsonl")
        logger = AuditLogger(path)
        for ev in events:
            logger.write(ev)

        if not os.path.exists(path):
            assert events == []
            return

        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    assert len(lines) == len(events)
    for line in lines:
        json.loads(line)  # 不丟例外即通過
