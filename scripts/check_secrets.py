"""金鑰檢查腳本（任務 1.2）。

掃描 git 追蹤的檔案，找 AWS 金鑰樣式；檢查 .env 沒有被 git 追蹤。
發現問題時印出檔名與行號並以非 0 結束碼離開，沒問題時印「未發現金鑰」。

也提供可被測試 import 的純函式（scan_text / scan_file），不需要 git 即可使用。
"""

from __future__ import annotations

import re
import subprocess
import sys

# AKIA / ASIA 開頭加 16 個大寫英數字
ACCESS_KEY_RE = re.compile(r"(?:AKIA|ASIA)[A-Z0-9]{16}")
# aws_secret_access_key 後接看起來像真金鑰的值（真實 Secret Key 為 40 個 A-Za-z0-9/+ 字元；
# 門檻設 20 個以上，避免把文件裡的「AWS_SECRET_ACCESS_KEY=`」或測試碼的字串拼接誤判成金鑰）
SECRET_KEY_RE = re.compile(
    r"aws_secret_access_key\s*[=:]\s*[\"']?[A-Za-z0-9/+]{20,}", re.IGNORECASE
)
# Bedrock API 金鑰：bedrock-api-key- 後面接一長串 base64
BEDROCK_API_KEY_RE = re.compile(r"bedrock-api-key-[A-Za-z0-9+/=_-]{40,}")


def scan_text(text: str) -> list[tuple[int, str]]:
    """回傳 (行號, 命中內容) 清單；行號從 1 起算。"""
    findings: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if ACCESS_KEY_RE.search(line):
            findings.append((lineno, "疑似 AWS Access Key"))
        if SECRET_KEY_RE.search(line):
            findings.append((lineno, "疑似 AWS Secret Access Key"))
        if BEDROCK_API_KEY_RE.search(line):
            findings.append((lineno, "疑似 Bedrock API 金鑰"))
    return findings


def scan_file(path: str) -> list[tuple[int, str]]:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return scan_text(f.read())
    except OSError:
        return []


def _git_tracked_files() -> list[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return []
    return [p for p in out.stdout.splitlines() if p.strip()]


def _env_is_tracked() -> bool:
    files = _git_tracked_files()
    return ".env" in files


def main() -> int:
    problems: list[str] = []

    if _env_is_tracked():
        problems.append(".env 被 git 追蹤了，請執行 git rm --cached .env")

    for path in _git_tracked_files():
        for lineno, kind in scan_file(path):
            problems.append(f"{path}:{lineno} {kind}")

    if problems:
        print("發現疑似金鑰或設定問題：")
        for p in problems:
            print("  - " + p)
        return 1

    print("未發現金鑰")
    return 0


if __name__ == "__main__":
    sys.exit(main())
