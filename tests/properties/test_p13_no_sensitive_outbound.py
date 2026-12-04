# Feature: pre-transfer-fraud-gatekeeper, Property 13: 送往 Bedrock 不含任何敏感片段
# Validates: Requirements 13.3, 13.10, 21.8
"""在貼上訊息中任意嵌入 LINE ID、電話、網址、銀行帳號，
Mock 收到的請求內容（system 指示與所有 messages）都不含其中任何一段；
命中 165 時只多了「命中」這個事實，LINE ID 本身不會送出。"""

import json
import os

from hypothesis import given
from hypothesis import strategies as st

from app.conversation import ConversationEngine
from app.line_id import LineIdMatcher
from app.llm_client import PASTE_HIT_FACT, MockBedrockClient
from app.models import RiskResult
from app.playbook import PlaybookLoader

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLAYBOOK = PlaybookLoader().load(os.path.join(ROOT, "data", "scam_playbook.json"))
RISK = RiskResult(score=100, level="HIGH", reasons=["收款帳戶開戶僅 20 天"], hit_rules=["R7"])
LISTED = "fake_mentor_888"

DIGITS = st.sampled_from(list("0123456789"))
LOWER = st.sampled_from(list("abcdefghijklmnopqrstuvwxyz"))


def _digits(n_min, n_max):
    return st.text(alphabet=DIGITS, min_size=n_min, max_size=n_max)


# LINE ID：字母開頭 + 底線 + 數字，與 system 指示裡的英文字不可能重疊
LINE_IDS = st.one_of(
    st.just(LISTED),
    st.builds(lambda a, b: a + "_" + b, st.text(alphabet=LOWER, min_size=2, max_size=6), _digits(2, 6)),
)
LINE_FRAGMENTS = st.builds(
    lambda ctx, ident: (ctx.format(id=ident), ident),
    st.sampled_from(["LINE：{id}", "LINE ID: {id}", "加賴 {id}", "@{id}", "line：@{id}"]),
    LINE_IDS,
)
PHONES = st.one_of(
    st.builds(lambda a, b, c: f"09{a}-{b}-{c}", _digits(2, 2), _digits(3, 3), _digits(3, 3)),
    st.builds(lambda a, b, c: f"09{a} {b} {c}", _digits(2, 2), _digits(3, 3), _digits(3, 3)),
    st.builds(lambda a: f"09{a}", _digits(8, 8)),
    st.builds(lambda a, b: f"02-{a}-{b}", _digits(4, 4), _digits(4, 4)),
)
URLS = st.one_of(
    st.builds(lambda h, p: f"https://{h}.test/{p}", st.text(alphabet=LOWER, min_size=3, max_size=8), st.text(alphabet=LOWER, max_size=6)),
    st.builds(lambda h: f"http://{h}.test", st.text(alphabet=LOWER, min_size=3, max_size=8)),
    st.builds(lambda h: f"www.{h}.test", st.text(alphabet=LOWER, min_size=3, max_size=8)),
)
ACCOUNTS = _digits(10, 16)

FRAGMENT = st.one_of(
    LINE_FRAGMENTS,
    PHONES.map(lambda s: (s, s)),
    URLS.map(lambda s: (s, s)),
    ACCOUNTS.map(lambda s: (s, s)),
)
FILLER = st.text(alphabet=st.sampled_from(list("王姐您好保證金今晚匯入才能出金喔有問題加我")), max_size=8)


def _outbound(mock):
    return [json.dumps(r.to_dict(), ensure_ascii=False) for r in mock.requests]


@given(st.lists(st.tuples(FILLER, FRAGMENT), min_size=1, max_size=6), st.booleans())
def test_paste_outbound_has_no_sensitive_fragment(pieces, reply_first):
    mock = MockBedrockClient(
        [
            {
                "reply": "我懂。你願意多說一點嗎？",
                "scam_type": "假投資",
                "stage": "要求保證金",
                "guessed_next_step": "",
                "red_flags": [],
                "confidence": 0.5,
            }
        ]
    )
    engine = ConversationEngine(mock, PLAYBOOK, RISK, line_matcher=LineIdMatcher(ids=[LISTED]))
    engine.start()
    if reply_first:
        engine.reply("老師說要先繳保證金")

    text = ""
    secrets = []
    for filler, (shown, secret) in pieces:
        text += filler + "，" + shown + "，"
        secrets.append(secret)

    result = engine.paste(text)
    # 再回覆一輪，確認歷史裡的貼上內容也已移除敏感片段
    if not engine.finished:
        engine.reply("那我該怎麼辦")

    for payload in _outbound(mock):
        for secret in secrets:
            assert secret not in payload, (secret, text)
    # 畫面與後台看到的貼上內容也已移除
    assert all(secret not in result.sanitized_text for secret in secrets)

    hit = LISTED in secrets
    assert result.hit_165 is hit
    paste_requests = [r for r in mock.requests if r.is_paste]
    assert len(paste_requests) == 1
    assert (PASTE_HIT_FACT in paste_requests[0].messages[-1]["content"]) is hit
