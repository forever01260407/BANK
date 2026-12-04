# Feature: pre-transfer-fraud-gatekeeper, Property 19: 稽核事件 JSON 往返
# Validates: Requirements 20.5
"""任意 AuditEvent 序列化為一行再 from_json_line，得到等價事件。"""

import json
from dataclasses import asdict

from hypothesis import given
from hypothesis import strategies as st

from app.audit import AuditLogger
from app.models import LEVELS, AuditEvent

TEXT = st.text(alphabet=st.sampled_from(list("ab 中文測試\n\t\"\\'，。0123")), max_size=20)


@st.composite
def audit_events(draw):
    return AuditEvent(
        sim_time=draw(st.one_of(st.none(), TEXT)),
        event_type=draw(TEXT),
        transfer=draw(
            st.one_of(
                st.none(),
                st.dictionaries(TEXT, st.one_of(st.integers(-1000, 1000), TEXT), max_size=4),
            )
        ),
        score=draw(st.one_of(st.none(), st.integers(0, 100))),
        level=draw(st.one_of(st.none(), st.sampled_from(LEVELS))),
        reasons=draw(st.one_of(st.none(), st.lists(TEXT, max_size=5))),
        entered_conversation=draw(st.one_of(st.none(), st.booleans())),
        conversation_rounds=draw(st.one_of(st.none(), st.integers(0, 4))),
        llm_analysis=draw(st.one_of(st.none(), st.dictionaries(TEXT, TEXT, max_size=4))),
        is_fallback=draw(st.one_of(st.none(), st.booleans())),
        user_choice=draw(st.one_of(st.none(), TEXT)),
        matched_line_ids=draw(st.one_of(st.none(), st.lists(TEXT, max_size=4))),
        care_call_result=draw(st.one_of(st.none(), TEXT)),
    )


@given(audit_events())
def test_audit_event_json_roundtrip(event):
    line = json.dumps(asdict(event), ensure_ascii=False)
    restored = AuditLogger.from_json_line(line)
    assert restored == event
