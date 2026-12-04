"""劇本庫載入器的單元測試（任務 7.3；需求 22.9）。

缺欄位、型別錯誤、scam_type 不在清單時，錯誤訊息指出欄位與所在劇本。
"""

import copy
import json
import os

import pytest

from app.playbook import PlaybookError, PlaybookLoader, guard_questions_for

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
PLAYBOOK_PATH = os.path.join(DATA_DIR, "scam_playbook.json")


def _raw():
    with open(PLAYBOOK_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _error_for(data):
    with pytest.raises(PlaybookError) as exc:
        PlaybookLoader().parse(data)
    return str(exc.value)


def test_placeholder_playbook_loads():
    # 任務 16：劇本庫已從 1–2 筆占位擴充為五種詐騙類型（evidence 仍待佑堂補上 165 原文），
    # 所以這裡只要求至少一筆；情境 B 需要的「假投資」內容仍逐項檢查。
    entries = PlaybookLoader().load(PLAYBOOK_PATH)
    assert len(entries) >= 1
    fake_invest = [e for e in entries if e.scam_type == "假投資"]
    assert fake_invest, "劇本庫至少要有「假投資」"
    e = fake_invest[0]
    stage_names = [s.name for s in e.stages]
    assert "小額獲利" in stage_names
    assert "要求保證金" in stage_names
    assert any(
        p.when == "老師說要先繳保證金才能出金"
        and p.predict == "繳了之後還會再以稅金、解凍費等名目要求匯款"
        for p in e.next_step_predictions
    )
    assert len(e.guard_questions) >= 3
    assert guard_questions_for(entries, "假投資") == e.guard_questions


def test_missing_guard_questions_names_field_and_entry():
    data = _raw()
    del data[0]["guard_questions"]
    msg = _error_for(data)
    assert "guard_questions" in msg
    assert "假投資" in msg
    assert "第 1 筆" in msg


def test_missing_nested_stage_field_names_field_and_entry():
    data = _raw()
    del data[0]["stages"][1]["evidence"]
    msg = _error_for(data)
    assert "evidence" in msg
    assert "stages[1]" in msg
    assert "假投資" in msg


def test_missing_prediction_field_names_field_and_entry():
    data = _raw()
    del data[1]["next_step_predictions"][0]["predict"]
    msg = _error_for(data)
    assert "predict" in msg
    assert "next_step_predictions[0]" in msg
    assert "第 2 筆" in msg
    assert data[1]["scam_type"] in msg


def test_wrong_type_names_field_and_entry():
    data = _raw()
    data[0]["stages"] = "不是陣列"
    msg = _error_for(data)
    assert "stages" in msg
    assert "型別錯誤" in msg
    assert "假投資" in msg

    data = _raw()
    data[0]["stages"][0]["order"] = "1"
    msg = _error_for(data)
    assert "order" in msg
    assert "型別錯誤" in msg

    data = _raw()
    data[0]["guard_questions"] = ["好問題", 3]
    msg = _error_for(data)
    assert "guard_questions" in msg
    assert "型別錯誤" in msg


def test_scam_type_not_in_list():
    data = _raw()
    data[0]["scam_type"] = "投資詐騙"
    msg = _error_for(data)
    assert "scam_type" in msg
    assert "投資詐騙" in msg


def test_missing_scam_type():
    data = _raw()
    del data[0]["scam_type"]
    msg = _error_for(data)
    assert "scam_type" in msg
    assert "第 1 筆" in msg


def test_top_level_must_be_list():
    msg = _error_for({"scam_type": "假投資"})
    assert "陣列" in msg


def test_load_missing_file_and_bad_json(tmp_path):
    missing = tmp_path / "nope.json"
    with pytest.raises(PlaybookError) as exc:
        PlaybookLoader().load(str(missing))
    assert "nope.json" in str(exc.value)

    bad = tmp_path / "bad.json"
    bad.write_text("[{", encoding="utf-8")
    with pytest.raises(PlaybookError) as exc:
        PlaybookLoader().load(str(bad))
    assert "bad.json" in str(exc.value)


def test_dump_then_load_file_roundtrip(tmp_path):
    loader = PlaybookLoader()
    entries = loader.load(PLAYBOOK_PATH)
    out = tmp_path / "copy.json"
    out.write_text(loader.dump(entries), encoding="utf-8")
    assert loader.load(str(out)) == entries
    # 輸出格式與 context.md 第 11 節相同：最外層陣列、欄位名稱一致
    data = json.loads(out.read_text(encoding="utf-8"))
    assert set(data[0].keys()) == {
        "scam_type",
        "source_url",
        "stages",
        "next_step_predictions",
        "guard_questions",
    }
    assert set(data[0]["stages"][0].keys()) == {
        "order",
        "name",
        "what_happens",
        "typical_phrases",
        "red_flags",
        "evidence",
    }
    assert copy.deepcopy(data) == _raw()
