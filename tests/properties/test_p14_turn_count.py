# Feature: pre-transfer-fraud-gatekeeper, Property 14: 對話輪次等於已回應的使用者回覆數
# Validates: Requirements 11.2, 13.12, 13.13
"""任意交錯的使用者回覆與貼上訊息序列（成功與失敗回應任意混合），
對話輪次等於已回應的使用者回覆數，且不超過 4；貼上不改變輪次。"""

import os

from hypothesis import given
from hypothesis import strategies as st

from app.conversation import (
    MAX_ROUNDS,
    ConversationClosedError,
    ConversationEngine,
    PasteRejectedError,
)
from app.line_id import LineIdMatcher
from app.llm_client import MockBedrockClient
from app.models import RiskResult
from app.playbook import PlaybookLoader

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLAYBOOK = PlaybookLoader().load(os.path.join(ROOT, "data", "scam_playbook.json"))
RISK = RiskResult(score=100, level="HIGH", reasons=["轉帳金額是你過去 90 天平常金額的 50 倍"], hit_rules=["R3"])
MATCHER = LineIdMatcher(ids=["fake_mentor_888"])

GOOD = {
    "reply": "我懂。你願意多說一點嗎？",
    "scam_type": "假投資",
    "stage": "要求保證金",
    "guessed_next_step": "會再要稅金",
    "red_flags": [],
    "confidence": 0.6,
}
ITEMS = st.sampled_from([GOOD, "壞掉的 JSON", MockBedrockClient.error("timeout"), MockBedrockClient.error("network")])
ACTIONS = st.lists(
    st.sampled_from(["reply", "paste", "paste_hit"]),
    max_size=12,
)


@given(st.lists(ITEMS, min_size=1, max_size=8), ACTIONS)
def test_rounds_equal_answered_replies(script, actions):
    engine = ConversationEngine(MockBedrockClient(script), PLAYBOOK, RISK, line_matcher=MATCHER)
    engine.start()
    answered = 0
    for i, action in enumerate(actions):
        before = engine.rounds
        if action == "reply":
            try:
                turn = engine.reply(f"回覆 {i}")
                answered += 1
                assert turn.round == answered
            except ConversationClosedError:
                assert before == MAX_ROUNDS
        else:
            text = "有問題加我 LINE：fake_mentor_888" if action == "paste_hit" else f"對方說今晚前要匯 {i}"
            try:
                result = engine.paste(text)
                assert result.rounds == before
            except PasteRejectedError:
                assert engine.paste_limit_reached or engine.finished
            assert engine.rounds == before  # 貼上不計入輪次
        assert engine.rounds == answered
        assert engine.rounds <= MAX_ROUNDS
