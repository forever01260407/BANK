"""本機資料載入（需求 22.3）。

讀取 data/accounts.json、data/transactions.json、data/watchlist.json；
檔案不存在或無法解析時丟出指出檔名的錯誤，讓後端啟動就失敗，
不用錯誤資料跑 Demo。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Optional

from app.models import ScoringContext


class DataLoadError(RuntimeError):
    """資料檔缺失或格式錯誤。"""


def _load_json(path: str) -> Any:
    if not os.path.exists(path):
        raise DataLoadError(f"找不到資料檔：{path}")
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        raise DataLoadError(f"資料檔無法解析：{path}（{exc}）") from exc


class DataStore:
    def __init__(self, data_dir: str = "data") -> None:
        self.data_dir = data_dir
        accounts_path = os.path.join(data_dir, "accounts.json")
        transactions_path = os.path.join(data_dir, "transactions.json")
        watchlist_path = os.path.join(data_dir, "watchlist.json")

        accounts_doc = _load_json(accounts_path)
        transactions_doc = _load_json(transactions_path)
        watchlist_doc = _load_json(watchlist_path)

        self.accounts: dict[str, dict] = {
            a["account_id"]: a for a in accounts_doc.get("accounts", [])
        }
        self.payees: dict[str, dict] = {
            p["account_id"]: p for p in accounts_doc.get("payees", [])
        }
        self.transactions: list[dict] = transactions_doc.get("transactions", [])
        self.watchlist: set[str] = {
            w["account_id"] for w in watchlist_doc.get("accounts", [])
        }

    def payee_profiles(self) -> list[dict]:
        """所有收款帳戶（含收款端金流欄位），供後台人頭帳戶偵測使用。"""
        return list(self.payees.values())

    def get_account(self, user_id: str) -> dict:
        acc = self.accounts.get(user_id)
        if acc is None:
            raise DataLoadError(f"找不到帳戶：{user_id}")
        return acc

    def has_history(self, from_account: str, to_account: str) -> bool:
        return any(
            t.get("from_account") == from_account and t.get("to_account") == to_account
            for t in self.transactions
        )

    def designated_added_days(self, user_id: str, to_account: str) -> Optional[int]:
        acc = self.get_account(user_id)
        for d in acc.get("designated_accounts", []):
            if d.get("account_id") == to_account:
                return d.get("added_days_ago")
        return None

    def designated_count_7d(self, user_id: str) -> int:
        acc = self.get_account(user_id)
        return sum(
            1
            for d in acc.get("designated_accounts", [])
            if d.get("added_days_ago") is not None and d.get("added_days_ago") <= 7
        )

    def build_scoring_context(
        self,
        user_id: str,
        to_account: str,
        amount: int,
        purpose: str,
        sim_time: datetime,
        call_on: bool,
    ) -> ScoringContext:
        acc = self.get_account(user_id)
        payee = self.payees.get(to_account, {})
        return ScoringContext(
            is_first_payee=not self.has_history(user_id, to_account),
            designated_added_days_ago=self.designated_added_days(user_id, to_account),
            designated_count_7d=self.designated_count_7d(user_id),
            median_90d=acc.get("transfer_median_90d", 0),
            balance=acc.get("balance", 0),
            amount=amount,
            purpose=purpose,
            payee_opened_days_ago=payee.get("opened_days_ago"),
            distinct_senders_24h=payee.get("distinct_senders_24h", 0),
            is_watchlisted=to_account in self.watchlist,
            sim_time=sim_time,
            call_on=call_on,
        )
