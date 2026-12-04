# Feature: pre-transfer-fraud-gatekeeper, Property 11: 同場備援問題不重複
# Validates: Requirements 12.12
"""任意成功／失敗交錯的 Mock 腳本與任意目前詐騙類型，
同場使用過的 guard_questions 與通用問題沒有重複。"""

import json
import os

from hypothesis import given
from hypothesis import strategies as st

from app.conversation import GENERIC_QUESTIONS, MAX_ROUNDS, ConversationEngine
from app.llm_client import MockBedrockClient
from app.models import SCAM_TYPES, RiskResult
from app.playbook import PlaybookLoader, guard_questions_for

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLAYBOOK = PlaybookLoader().load(os.path.join(ROOT, "data", "scam_playbook.json"))
RISK = RiskResult(score=100, level="HIGH", reasons=["收款帳戶開戶僅 20 天"], hit_rules=["R7"])

ALL_QUESTIONS = set(GENERIC_QUESTIONS)
for _t in SCAM_TYPES:
    ALL_QUESTIONS.update(guard_questions_for(PLAYBOOK, _t))


def _success(scam_type):
    return json.dumps(
        {
            "reply": "我懂你的擔心。你願意多說一點嗎？",
            "scam_type": scam_type,
            "stage": "某個階段",
            "guessed_next_step": "對方可能會再要求匯款",
            "red_flags": [],
            "confidence": 0.6,
        },
        ensure_ascii=False,
    )


ERRORS = st.sampled_from(
    [
        MockBedrockClient.error("timeout"),
        MockBedrockClient.error("network"),
        MockBedrockClient.error("credential"),
        "壞掉的 JSON",
    ]
)
SUCCESSES = st.one_of(st.sampled_from(SCAM_TYPES), st.text(max_size=5)).map(_success)


@given(
    st.lists(st.one_of(ERRORS, SUCCESSES), min_size=1, max_size=MAX_ROUNDS),
    st.sampled_from(SCAM_TYPES),
)
def test_fallback_questions_never_repeat_within_a_conversation(script, initial_type):
    engine = ConversationEngine(MockBedrockClient(script), PLAYBOOK, RISK)
    engine.start()
    engine.current_scam_type = initial_type  # 任意目前詐騙類型

    used = []
    for i in range(MAX_ROUNDS):
        turn = engine.reply(f"第 {i + 1} 則回覆")
        if turn.is_fallback:
            assert turn.fallback_question is not None
            assert turn.fallback_question in ALL_QUESTIONS
            assert turn.reply.startswith(turn.fallback_question)
            used.append(turn.fallback_question)

    assert len(used) == len(set(used))
    assert used == engine.used_questions
