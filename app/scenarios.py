"""四筆 Demo 情境的預設（需求 1.1、2.1、3.1、4.1、5.2、5.3、6.3、6.9、6.10）。

每組預設包含：目前使用者、模擬時間、表單內容（收款帳號、金額、用途）、
「模擬：通話中」開關（B 開啟；A、C、D 關閉）。
"""

from __future__ import annotations

from datetime import datetime

SCENARIOS: dict[str, dict] = {
    "A": {
        "id": "A",
        "user_id": "user_chen",
        "owner": "小陳",
        "sim_time": datetime(2026, 3, 1, 10, 0, 0),
        "to_account": "landlord_001",
        "amount": 15000,
        "purpose": "房租",
        "call_on": False,
    },
    "B": {
        "id": "B",
        "user_id": "user_wang",
        "owner": "王阿姨",
        "sim_time": datetime(2026, 3, 15, 23, 0, 0),
        "to_account": "mentor_acc",
        "amount": 150000,
        "purpose": "投資",
        "call_on": True,
    },
    "C": {
        "id": "C",
        "user_id": "user_chen",
        "owner": "小陳",
        "sim_time": datetime(2026, 3, 20, 14, 30, 0),
        "to_account": "seller_777",
        "amount": 3000,
        "purpose": "網拍（二手票）",
        "call_on": False,
    },
    "D": {
        "id": "D",
        "user_id": "user_chen",
        "owner": "小陳",
        "sim_time": datetime(2026, 3, 22, 11, 0, 0),
        "to_account": "scam_landlord",
        "amount": 8000,
        "purpose": "訂金",
        "call_on": False,
    },
}
