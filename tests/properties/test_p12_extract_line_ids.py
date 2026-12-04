# Feature: pre-transfer-fraud-gatekeeper, Property 12: 抽出每一個嵌入的 LINE ID
# Validates: Requirements 13.1, 13.9
"""在任意中文文字中嵌入 0 到多個符合格式的 LINE ID（含 @／＠ 前綴與「LINE：」等語境），
每一個都被抽出（去掉 @ 前綴後比對，不分大小寫）。"""

from hypothesis import given
from hypothesis import strategies as st

from app.line_id import LineIdMatcher

MATCHER = LineIdMatcher(ids=[])

FILLER = st.text(
    alphabet=st.sampled_from(list("王姐您好保證金今晚匯入才能出金喔有問題加我老師說，。！？ ")),
    max_size=12,
)

# 格式：英文字母開頭、中間可有 . _ -、英數字結尾，總長 4–19
LINE_IDS = st.builds(
    lambda first, middle, last: first + middle + last,
    st.sampled_from(list("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")),
    st.text(alphabet=st.sampled_from(list("abcdefghijklmnopqrstuvwxyz0123456789._-")), min_size=2, max_size=17),
    st.sampled_from(list("abcdefghijklmnopqrstuvwxyz0123456789")),
)

CONTEXTS = st.sampled_from(
    [
        "LINE：{id}",
        "LINE: {id}",
        "line id：{id}",
        "LINE ID: @{id}",
        "Line：@{id}",
        "加賴 {id}",
        "@{id}",
        "＠{id}",
    ]
)


@given(st.lists(st.tuples(FILLER, CONTEXTS, LINE_IDS), max_size=5), FILLER)
def test_every_embedded_line_id_is_extracted(pieces, tail):
    text = ""
    embedded = []
    for filler, ctx, ident in pieces:
        # 每段之間用中文標點隔開，讓 LINE ID 前後都不是英數字
        text += filler + "，" + ctx.format(id=ident) + "，"
        embedded.append(ident)
    text += tail

    extracted = {x.lower() for x in MATCHER.extract_line_ids(text)}
    for ident in embedded:
        assert ident.lower() in extracted, (ident, text, extracted)
    if not embedded:
        assert MATCHER.extract_line_ids(text) == []
