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
            # account_no：App 首頁顯示用的假帳號（999 是示範銀行的假代碼）
            "account_no": "999-0012-345678",
            "balance": 48000,
            "opened_days_ago": 900,
            "transfer_median_90d": 12000,
            # nickname：使用者自己取的約定帳戶暱稱（只在 App 顯示，不影響評分）
            "designated_accounts": [
                {"account_id": "landlord_001", "added_days_ago": 400, "nickname": "房東 林先生"}
            ],
        },
        {
            "account_id": "user_wang",
            "owner": "王阿姨",
            "account_no": "999-0027-881203",
            "balance": 158000,
            "opened_days_ago": 1500,
            "transfer_median_90d": 3000,
            "designated_accounts": [
                {"account_id": "mentor_acc", "added_days_ago": 3, "nickname": "投資老師"}
            ],
        },
    ],
    # 收款帳戶。前四筆是 A–D 的收款人；後三筆只出現在後台「收款端監控」。
    # 收款端金流欄位（人頭帳戶偵測用，不影響轉出端的風險評分）：
    #   declared_profile：開戶時申報的身分；declared_monthly_income：申報月收入（0＝未申報）
    #   inflow_24h／outflow_24h：近 24 小時匯入／轉出總額
    #   avg_hold_minutes：錢匯入後平均停留幾分鐘就轉出（null＝沒有轉出）
    #   first_time_sender_ratio：近 24 小時匯款人中第一次匯給這個帳戶的比例
    #   atm_withdrawals_24h：近 24 小時 ATM 提領次數
    "payees": [
        {
            "account_id": "landlord_001", "opened_days_ago": 420, "distinct_senders_24h": 1, "is_watchlisted": False,
            "declared_profile": "上班族", "declared_monthly_income": 60000,
            "inflow_24h": 15000, "outflow_24h": 0, "avg_hold_minutes": None,
            "first_time_sender_ratio": 0.0, "atm_withdrawals_24h": 0,
        },
        {
            "account_id": "mentor_acc", "opened_days_ago": 20, "distinct_senders_24h": 2, "is_watchlisted": False,
            "declared_profile": "學生", "declared_monthly_income": 18000,
            "inflow_24h": 310000, "outflow_24h": 302000, "avg_hold_minutes": 12,
            "first_time_sender_ratio": 1.0, "atm_withdrawals_24h": 6,
        },
        {
            "account_id": "seller_777", "opened_days_ago": 180, "distinct_senders_24h": 14, "is_watchlisted": False,
            "declared_profile": "個人賣家", "declared_monthly_income": 25000,
            "inflow_24h": 42000, "outflow_24h": 39000, "avg_hold_minutes": 95,
            "first_time_sender_ratio": 1.0, "atm_withdrawals_24h": 2,
        },
        {
            "account_id": "scam_landlord", "opened_days_ago": 9, "distinct_senders_24h": 6, "is_watchlisted": True,
            "declared_profile": "無業", "declared_monthly_income": 0,
            "inflow_24h": 48000, "outflow_24h": 47000, "avg_hold_minutes": 20,
            "first_time_sender_ratio": 1.0, "atm_withdrawals_24h": 3,
        },
        {
            "account_id": "acct_0381", "opened_days_ago": 15, "distinct_senders_24h": 23, "is_watchlisted": False,
            "declared_profile": "學生", "declared_monthly_income": 15000,
            "inflow_24h": 486000, "outflow_24h": 480000, "avg_hold_minutes": 8,
            "first_time_sender_ratio": 0.96, "atm_withdrawals_24h": 9,
        },
        {
            "account_id": "shop_0912", "opened_days_ago": 2100, "distinct_senders_24h": 38, "is_watchlisted": False,
            "declared_profile": "早餐店", "declared_monthly_income": 120000,
            "inflow_24h": 9500, "outflow_24h": 0, "avg_hold_minutes": None,
            "first_time_sender_ratio": 0.18, "atm_withdrawals_24h": 0,
        },
        {
            "account_id": "acct_2207", "opened_days_ago": 25, "distinct_senders_24h": 1, "is_watchlisted": False,
            "declared_profile": "上班族", "declared_monthly_income": 32000,
            "inflow_24h": 32000, "outflow_24h": 3000, "avg_hold_minutes": None,
            "first_time_sender_ratio": 1.0, "atm_withdrawals_24h": 1,
        },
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
