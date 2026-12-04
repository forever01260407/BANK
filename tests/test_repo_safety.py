"""程式庫安全檢查的單元測試（任務 1.3）。

不在原始碼中寫出完整的假金鑰，改在執行時組出樣式字串。
"""

import os

from scripts.check_secrets import scan_text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def test_gitignore_has_required_entries():
    content = _read(os.path.join(ROOT, ".gitignore"))
    for entry in [".env", "logs/", "data/raw/", "models/"]:
        assert entry in content, f".gitignore 應包含 {entry}"


def test_env_example_key_fields_are_empty():
    content = _read(os.path.join(ROOT, ".env.example"))
    keys = ["AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"]
    lines = content.splitlines()
    for key in keys:
        matched = [ln for ln in lines if ln.strip().startswith(key + "=")]
        assert matched, f".env.example 應有 {key} 欄位"
        for ln in matched:
            value = ln.split("=", 1)[1].strip()
            assert value == "", f"{key} 的值應留空，實際為：{value!r}"


def test_scan_detects_access_key_built_at_runtime():
    fake_access_key = "AKIA" + "A" * 16  # 執行時才組出，原始碼中沒有完整樣式
    findings = scan_text(f"some_var = {fake_access_key}")
    assert findings, "應偵測到疑似 Access Key"


def test_scan_detects_secret_key_built_at_runtime():
    fake_secret = "aws_secret_access_key=" + "x" * 24
    findings = scan_text(fake_secret)
    assert findings, "應偵測到疑似 Secret Access Key"


def test_scan_clean_text_has_no_findings():
    assert scan_text("這是一行正常的設定\nAWS_SECRET_ACCESS_KEY=\n") == []


def test_scan_ignores_docs_and_test_code_mentions():
    # 文件裡寫欄位名稱、測試碼裡拼接字串，都不是真的金鑰
    doc_line = "`AWS_ACCESS_KEY_ID=`、`AWS_SECRET_ACCESS_KEY=`、`AWS_SESSION_TOKEN=`"
    code_line = 'fake = "aws_secret_access_key=" + "x" * 24'
    placeholder = "AWS_SECRET_ACCESS_KEY=<你的金鑰>"
    assert scan_text(f"{doc_line}\n{code_line}\n{placeholder}\n") == []


def test_scan_detects_bedrock_api_key_built_at_runtime():
    fake_key = "bedrock-api-key-" + "Q" * 60  # 執行時才組出
    findings = scan_text(f"AWS_BEARER_TOKEN_BEDROCK={fake_key}")
    assert findings, "應偵測到疑似 Bedrock API 金鑰"
