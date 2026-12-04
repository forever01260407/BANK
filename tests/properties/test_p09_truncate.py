# Feature: pre-transfer-fraud-gatekeeper, Property 9: 回覆截斷為前綴且不超過 3 句
# Validates: Requirements 11.13, 11.17
"""任意文字（含空字串、連續標點、無標點）截斷結果是原文前綴且不超過 3 句；
原文不超過 3 句時與原文相同。"""

from hypothesis import given
from hypothesis import strategies as st

from app.conversation import split_sentences, truncate_reply

PUNCT_HEAVY = st.text(alphabet=st.sampled_from(list("一二三ab 。！？!?\n")), max_size=40)
ANY_TEXT = st.one_of(PUNCT_HEAVY, st.text(max_size=60))


def test_examples():
    assert truncate_reply("一。二！三？四。", 3) == "一。二！三？"
    assert truncate_reply("一。。二！？三", 3) == "一。。二！？三"
    assert truncate_reply("", 3) == ""
    assert truncate_reply("沒有標點的一段話", 3) == "沒有標點的一段話"
    assert split_sentences("一。二！！三") == ["一。", "二！！", "三"]


@given(ANY_TEXT)
def test_truncate_is_prefix_with_at_most_three_sentences(text):
    sentences = split_sentences(text)
    assert "".join(sentences) == text

    result = truncate_reply(text, 3)
    assert text.startswith(result)
    assert len(split_sentences(result)) <= 3
    if len(sentences) <= 3:
        assert result == text
    else:
        assert len(split_sentences(result)) == 3
