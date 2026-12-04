"""LineIdMatcher 的範例測試（任務 12.2 的手動驗證範例；需求 13.1–13.3、13.9、22.5、22.12）。"""

import os

from app.line_id import REMOVED, LineIdMatcher, build_line_matcher, load_line_id_csv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
FAKE_CSV = os.path.join(DATA_DIR, "165_line_ids.csv")


def test_fake_list_has_header_and_demo_id():
    with open(FAKE_CSV, "r", encoding="utf-8") as f:
        assert f.readline().strip() == "line_id,reported_date,category"
    ids = load_line_id_csv(FAKE_CSV)
    assert "fake_mentor_888" in ids
    # 只放明顯是假的 ID
    assert all(("fake" in i) or ("test" in i) for i in ids)


def test_manual_verification_example():
    m = LineIdMatcher([FAKE_CSV])
    text = "有問題加我 LINE：fake_mentor_888，電話 0900-000-000，網址 https://example.invalid"
    ids = m.extract_line_ids(text)
    assert ids == ["fake_mentor_888"]
    assert m.match_165(ids) == ["fake_mentor_888"]
    stripped = m.strip_sensitive(text)
    for fragment in ("fake_mentor_888", "0900-000-000", "https://example.invalid", "example.invalid"):
        assert fragment not in stripped
    assert REMOVED in stripped
    assert stripped.startswith("有問題加我 LINE：")


def test_mentor_message_strip_keeps_normal_text():
    m = LineIdMatcher([FAKE_CSV])
    text = "王姐您好，保證金今晚 12 點前匯入才能出金喔，有問題加我 LINE：fake_mentor_888"
    assert m.strip_sensitive(text) == "王姐您好，保證金今晚 12 點前匯入才能出金喔，有問題加我 LINE：" + REMOVED


def test_at_prefix_and_case_insensitive_match():
    m = LineIdMatcher(ids=["@Fake_Mentor_888"])
    assert m.match_165(["fake_mentor_888"]) == ["fake_mentor_888"]
    assert m.extract_line_ids("加我 ＠fake_mentor_888 喔") == ["fake_mentor_888"]
    # email 不是 LINE ID
    assert m.extract_line_ids("寄到 someone@mail.test") == []


def test_bank_account_and_landline_are_stripped():
    m = LineIdMatcher(ids=[])
    out = m.strip_sensitive("匯到 12345678901234，或打 02-2345-6789")
    assert "12345678901234" not in out
    assert "02-2345-6789" not in out


def test_unreadable_list_counts_as_no_hit(tmp_path):
    warnings = []
    m = LineIdMatcher([str(tmp_path / "missing.csv")], warn=warnings.append)
    assert m.match_165(["fake_mentor_888"]) == []
    assert warnings and "165 名單" in warnings[0]


def test_real_list_is_merged_with_fake_list_when_present(tmp_path):
    data_dir = tmp_path / "data"
    (data_dir / "raw").mkdir(parents=True)
    (data_dir / "165_line_ids.csv").write_text(
        "line_id,reported_date,category\nfake_mentor_888,2026-01-02,假投資\n", encoding="utf-8"
    )
    m, label = build_line_matcher(str(data_dir))
    assert "找不到真實名單" in label
    assert m.match_165(["real_like_id_01"]) == []

    # 真實名單的欄位名稱不一定是 line_id：依欄位名稱找出 LINE ID 欄位
    (data_dir / "raw" / "165_line_ids_real.csv").write_text(
        "編號,LINE帳號,通報日期\n1,real_like_id_01,2026-01-01\n", encoding="utf-8-sig"
    )
    m, label = build_line_matcher(str(data_dir))
    assert "真實名單" in label and "Demo 假名單" in label
    assert m.match_165(["real_like_id_01", "fake_mentor_888"]) == ["real_like_id_01", "fake_mentor_888"]
