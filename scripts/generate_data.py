"""合成資料產生腳本（任務 2.2）。

產生 data/accounts.json、data/transactions.json、data/watchlist.json，
數值依 design.md「四筆情境的背景數值與試算」與「Data Models」。
只用明顯是假的名稱與帳號代碼，不含真實個資或真實銀行名稱。

輸出為固定內容（ensure_ascii=False、indent=2、尾端換行），
重複執行不會產生 git diff。
"""

from __future__ import annotations

import json
import os

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

ACCOUNTS = {
    "accounts": [
        {
            "account_id": "user_chen",
            "owner": "小陳",
            "balance": 48000,
            "opened_days_ago": 900,
            "transfer_median_90d": 12000,
            "designated_accounts": [
                {"account_id": "landlord_001", "added_days_ago": 400}
            ],
        },
        {
            "account_id": "user_wang",
            "owner": "王阿姨",
            "balance": 158000,
            "opened_days_ago": 1500,
            "transfer_median_90d": 3000,
            "designated_accounts": [
                {"account_id": "mentor_acc", "added_days_ago": 3}
            ],
        },
    ],
    "payees": [
        {"account_id": "landlord_001", "opened_days_ago": 420, "distinct_senders_24h": 1, "is_watchlisted": False},
        {"account_id": "mentor_acc", "opened_days_ago": 20, "distinct_senders_24h": 2, "is_watchlisted": False},
        {"account_id": "seller_777", "opened_days_ago": 180, "distinct_senders_24h": 14, "is_watchlisted": False},
        {"account_id": "scam_landlord", "opened_days_ago": 9, "distinct_senders_24h": 6, "is_watchlisted": True},
    ],
}

TRANSACTIONS = {
    "transactions": [
        {"from_account": "user_chen", "to_account": "landlord_001", "amount": 15000, "sim_time": "2025-09-01T10:00:00", "purpose": "房租"},
        {"from_account": "user_chen", "to_account": "landlord_001", "amount": 15000, "sim_time": "2025-10-01T10:00:00", "purpose": "房租"},
        {"from_account": "user_chen", "to_account": "landlord_001", "amount": 15000, "sim_time": "2025-11-01T10:00:00", "purpose": "房租"},
    ]
}

WATCHLIST = {
    "accounts": [
        {"account_id": "scam_landlord", "reason": "已被通報為警示帳戶"}
    ]
}


def _write_json(name: str, obj: object) -> None:
    path = os.path.join(DATA_DIR, name)
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text + "\n")
    print(f"已寫入 {path}")


def main() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    _write_json("accounts.json", ACCOUNTS)
    _write_json("transactions.json", TRANSACTIONS)
    _write_json("watchlist.json", WATCHLIST)


if __name__ == "__main__":
    main()
