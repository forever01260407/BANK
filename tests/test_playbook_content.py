"""正式劇本庫的驗證（任務 16.2；需求 11.4、22.7–22.9）。

- 用 PlaybookLoader 載入 data/scam_playbook.json；
- 依 context.md 第 7 節的清理規則檢查：source_url 以外沒有網址，沒有電話、帳號、LINE ID 或具體金額；
- guard_questions 是問句、沒有指責語氣；
- MockBedrockClient.demo_script_b() 的階段與猜測和「假投資」劇本一致（任務 16.2 第二點）。

佑堂換上 165 原文引用（evidence）與真實 source_url 後，這些測試仍應通過。
"""

import json
import os
import re

from app.llm_client import DEMO_B_GUESS, MockBedrockClient
from app.models import SCAM_TYPES
from app.playbook import PlaybookLoader

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLAYBOOK_PATH = os.path.join(ROOT, "data", "scam_playbook.json")

URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)
PHONE_RE = re.compile(r"09\d{2}[-\s]?\d{3}[-\s]?\d{3}|0\d{1,2}[-\s]?\d{6,8}")
LONG_DIGITS_RE = re.compile(r"\d{6,}")  # 帳號或沒寫單位的金額（165、年份這類短數字可以）
AMOUNT_RE = re.compile(r"\d[\d,]*\s*(?:元|萬|千|塊)")
HANDLE_RE = re.compile(r"[@＠][A-Za-z0-9]")
ACCUSING = ("你被騙了", "你很笨", "怎麼會相信")


def _entries():
    return PlaybookLoader().load(PLAYBOOK_PATH)


def _texts_except_source_url(entry):
    yield entry.scam_type
    for s in entry.stages:
        yield s.name
        yield s.what_happens
        yield s.evidence
        yield from s.typical_phrases
        yield from s.red_flags
    for p in entry.next_step_predictions:
        yield p.when
        yield p.predict
        yield p.evidence
    yield from entry.guard_questions


def test_playbook_loads_and_types_are_valid():
    entries = _entries()
    assert entries
    for e in entries:
        assert e.scam_type in SCAM_TYPES and e.scam_type != "不確定"
        assert e.stages, e.scam_type
        assert e.next_step_predictions, e.scam_type
        assert e.guard_questions, e.scam_type
        assert [s.order for s in e.stages] == sorted(s.order for s in e.stages)


def test_fake_investment_first_for_scenario_b():
    # 情境 B 需要「假投資」；載入器的錯誤訊息測試也以第 1 筆為「假投資」
    assert _entries()[0].scam_type == "假投資"


def test_cleaning_rules_from_context_section_7():
    for e in _entries():
        for text in _texts_except_source_url(e):
            assert not URL_RE.search(text), (e.scam_type, text)
            assert not PHONE_RE.search(text), (e.scam_type, text)
            assert not LONG_DIGITS_RE.search(text), (e.scam_type, text)
            assert not AMOUNT_RE.search(text), (e.scam_type, text)
            assert not HANDLE_RE.search(text), (e.scam_type, text)


def test_guard_questions_are_questions_without_blame():
    for e in _entries():
        for q in e.guard_questions:
            assert q.endswith(("？", "?")), q
            assert not any(word in q for word in ACCUSING), q
        assert len(e.guard_questions) == len(set(e.guard_questions)), e.scam_type


def test_file_is_valid_json_array_with_context_section_11_fields():
    with open(PLAYBOOK_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    assert isinstance(data, list)
    for entry in data:
        assert set(entry) == {"scam_type", "source_url", "stages", "next_step_predictions", "guard_questions"}
        assert isinstance(entry["source_url"], str) and entry["source_url"]


def test_mock_script_b_matches_fake_investment_playbook():
    fake_invest = [e for e in _entries() if e.scam_type == "假投資"][0]
    stage_names = {s.name for s in fake_invest.stages}
    mock = MockBedrockClient.demo_script_b()
    for item in mock.script:
        assert item["scam_type"] == "假投資"
        assert item["stage"] in stage_names
        assert item["guessed_next_step"] == DEMO_B_GUESS
    # Mock 的猜測與劇本「保證金 → 稅金、解凍費」的預測一致
    pred = [p for p in fake_invest.next_step_predictions if "保證金" in p.when]
    assert pred, "假投資劇本要有「保證金」相關的下一步預測"
    for word in ("稅金", "解凍費"):
        assert word in pred[0].predict
        assert word in DEMO_B_GUESS
