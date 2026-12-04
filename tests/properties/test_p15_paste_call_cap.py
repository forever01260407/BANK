# Feature: pre-transfer-fraud-gatekeeper, Property 15: 貼上觸發的 LLM 呼叫不超過 3 次
# Validates: Requirements 13.15, 13.20
"""任意交錯的使用者回覆與貼上訊息序列（含超過 3 則貼上），
Mock 收到標記為貼上觸發（is_paste=True）的請求不超過 3 次；被拒絕的貼上不呼叫 LLM。"""

import os

from hypothesis import given
from hypothesis import strategies as st

from app.conversation import (
    MAX_PASTES,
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
RISK = RiskResult(score=100, level="HIGH", reasons=["收款帳戶開戶僅 20 天"], hit_rules=["R7"])
MATCHER = LineIdMatcher(ids=["fake_mentor_888"])

ITEMS = st.sampled_from(
    [
        '{"reply": "好。", "scam_type": "假投資", "stage": "", "guessed_next_step": "", "red_flags": [], "confidence": 0.5}',
        "不是 JSON",
        MockBedrockClient.error("timeout"),
        MockBedrockClient.error("credential"),
    ]
)


@given(
    st.lists(ITEMS, min_size=1, max_size=6),
    st.lists(st.sampled_from(["reply", "paste"]), min_size=0, max_size=14),
    st.booleans(),
)
def test_paste_triggered_calls_capped(script, actions, use_demo_mock):
    mock = MockBedrockClient.demo_script_b() if use_demo_mock else MockBedrockClient(script)
    engine = ConversationEngine(mock, PLAYBOOK, RISK, line_matcher=MATCHER)
    engine.start()

    for i, action in enumerate(actions):
        calls_before = mock.calls
        if action == "reply":
            try:
                engine.reply(f"回覆 {i}")
                assert mock.calls == calls_before + 1
            except ConversationClosedError:
                assert mock.calls == calls_before
        else:
            try:
                engine.paste(f"老師說保證金今晚要匯，加我 LINE：fake_mentor_888（{i}）")
                assert mock.calls == calls_before + 1
            except PasteRejectedError:
                assert mock.calls == calls_before  # 被拒絕時不呼叫 LLM
        paste_requests = [r for r in mock.requests if r.is_paste]
        assert len(paste_requests) <= MAX_PASTES
        assert len(paste_requests) == engine.paste_count
