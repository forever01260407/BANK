# Feature: pre-transfer-fraud-gatekeeper, Property 10: 任一 Bedrock 錯誤都走備援且對話可操作
# Validates: Requirements 12.2, 12.8
"""從「壞 JSON、缺欄位、timeout、network、credential」任意組合產生 Mock 腳本，
每則回覆都得到非空的備援 reply，輪次正確增加，未滿 4 輪前仍可回覆。"""

import os

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.conversation import MAX_ROUNDS, ConversationClosedError, ConversationEngine
from app.llm_client import MockBedrockClient
from app.models import RiskResult
from app.playbook import PlaybookLoader

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLAYBOOK = PlaybookLoader().load(os.path.join(ROOT, "data", "scam_playbook.json"))
RISK = RiskResult(
    score=100,
    level="HIGH",
    reasons=["轉帳金額是你過去 90 天平常金額的 50 倍"],
    hit_rules=["R3"],
)

BAD_ITEMS = [
    "這不是 JSON",
    "{",
    "[]",
    "null",
    '{"reply": "只有 reply"}',
    '{"reply": "缺 confidence", "scam_type": "假投資", "stage": "", "guessed_next_step": "", "red_flags": []}',
    '{"reply": "   ", "scam_type": "假投資", "stage": "", "guessed_next_step": "", "red_flags": [], "confidence": 0.5}',
    MockBedrockClient.error("timeout"),
    MockBedrockClient.error("network"),
    MockBedrockClient.error("credential"),
    MockBedrockClient.error("not_configured"),
]

USER_TEXT = st.text(alphabet=st.sampled_from(list("老師保證金家人是不好嗯 ")), min_size=1, max_size=12).filter(
    lambda s: s.strip()
)


@given(
    st.lists(st.sampled_from(BAD_ITEMS), min_size=1, max_size=6),
    st.lists(USER_TEXT, min_size=MAX_ROUNDS, max_size=MAX_ROUNDS),
)
def test_every_error_yields_fallback_and_conversation_stays_usable(script, texts):
    mock = MockBedrockClient(script)
    engine = ConversationEngine(mock, PLAYBOOK, RISK)
    engine.start()

    for i, text in enumerate(texts, start=1):
        assert not engine.finished  # 未滿 4 輪前仍可回覆
        turn = engine.reply(text)
        assert turn.is_fallback is True
        assert turn.analysis is None
        assert turn.reply.strip()
        assert turn.round == i
        assert engine.rounds == i
        assert turn.finished == (i == MAX_ROUNDS)

    assert mock.calls == MAX_ROUNDS
    # 備援不產生猜測的下一步
    assert engine.guessed_next_step is None
    with pytest.raises(ConversationClosedError):
        engine.reply("還有話想說")
    assert mock.calls == MAX_ROUNDS
