"""介面品牌與文字檢查（任務 17.3；需求 24.1–24.4）。

掃描 static/、app/ 與劇本庫，不含禁用的真實銀行名稱，且畫面上有「示範銀行」。
（禁用清單只寫在這個測試檔裡；tests/ 不在掃描範圍。）
"""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BANNED_BANK_NAMES = [
    "華南",
    "台灣銀行",
    "臺灣銀行",
    "土地銀行",
    "合作金庫",
    "第一銀行",
    "彰化銀行",
    "兆豐",
    "國泰世華",
    "中國信託",
    "玉山銀行",
    "富邦",
    "台新",
    "永豐",
    "元大銀行",
    "凱基",
    "星展",
    "渣打",
    "匯豐",
    "花旗",
    "中華郵政",
    "將來銀行",
    "LINE Bank",
]


def _files():
    for folder, exts in (("static", (".html", ".js", ".css")), ("app", (".py",))):
        base = os.path.join(ROOT, folder)
        for dirpath, _, names in os.walk(base):
            if "__pycache__" in dirpath:
                continue
            for name in names:
                if name.endswith(exts):
                    yield os.path.join(dirpath, name)
    yield os.path.join(ROOT, "data", "scam_playbook.json")


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def test_no_real_bank_names():
    for path in _files():
        text = _read(path)
        for name in BANNED_BANK_NAMES:
            assert name not in text, f"{os.path.relpath(path, ROOT)} 出現真實銀行名稱「{name}」"


def test_demo_bank_name_is_shown():
    html = _read(os.path.join(ROOT, "static", "index.html"))
    assert "示範銀行" in html
    assert re.search(r"<title>[^<]*示範銀行[^<]*</title>", html)
    assert "示範銀行" in _read(os.path.join(ROOT, "app", "delay.py"))  # 專員來電驗證文字


def test_page_language_is_traditional_chinese():
    html = _read(os.path.join(ROOT, "static", "index.html"))
    assert 'lang="zh-Hant"' in html
    for label in ("Demo 控制列", "銀行後台面板", "確認轉帳", "模型第二意見", "快轉 24 小時"):
        assert label in html
