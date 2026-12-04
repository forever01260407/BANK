"""直接擋下（警示帳戶）時給使用者的說明：為什麼不能轉、錢在哪裡、對方接下來可能怎麼說、可以怎麼確認。

設計原則：
- 擋下是規定，不是選擇：警示帳戶已暫停所有交易，所以畫面上沒有「仍要轉帳」，也沒有轉接專員放行。
- 但不讓使用者停在死路：先說錢還在，再說原因，再提醒「對方給的新帳戶也很可能是詐騙」，
  最後給可以做的事（撥打 165、通報這個收款人）。
- 全部是固定文字，依轉帳用途挑一組，不呼叫 LLM。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BlockGuide:
    topic: str
    next_moves: tuple[str, ...]  # 對方接下來可能會說的話
    checks_title: str
    checks: tuple[str, ...]  # 付款前可以先確認的事


WHY_TEXT = "警示帳戶已依規定暫停所有交易，任何人都無法轉入。這不是你的操作有問題。"
NEW_ACCOUNT_WARNING = "如果對方改給你另一個帳戶，那個帳戶也很可能是詐騙。"
ALREADY_PAID_TEXT = "如果之前已經匯過錢給這個帳戶，請馬上撥打 165 報案。"

REPORT_CHANNELS: tuple[str, ...] = ("租屋或拍賣網站", "社群社團", "LINE 或私訊", "電話", "其他")

RENTAL = BlockGuide(
    topic="租屋",
    next_moves=(
        "「銀行系統有問題，改匯到這個帳戶就好」",
        "「很多人在問，今天不付訂金就租給別人」",
        "「我人在外地，先付訂金，鑰匙用寄的」",
    ),
    checks_title="付租屋訂金前，可以先這樣確認",
    checks=(
        "先到現場看房，再付訂金",
        "請房東出示權狀或房屋稅單，和身分證姓名對照",
        "透過租屋平台或仲介的正式管道付款，並保留紀錄",
    ),
)

SHOPPING = BlockGuide(
    topic="網購",
    next_moves=(
        "「帳戶被凍結了，改匯到這個帳戶」",
        "「付款沒成功，照我說的操作網路銀行解除」",
    ),
    checks_title="付款前，可以先這樣確認",
    checks=(
        "回到拍賣平台，用平台的付款或保障機制",
        "收款帳戶的戶名，要和賣家名字一樣",
    ),
)

INVESTMENT = BlockGuide(
    topic="投資",
    next_moves=(
        "「這個帳戶滿額了，改匯到新的監管帳戶」",
        "「不補繳的話，之前的獲利會被沒收」",
    ),
    checks_title="匯款前，可以先這樣確認",
    checks=(
        "到金管會網站查這家公司是不是合法業者",
        "保證獲利、要先繳費才能出金的，幾乎都是詐騙",
    ),
)

GENERIC = BlockGuide(
    topic="一般",
    next_moves=(
        "「這個帳戶有問題，改匯到另一個帳戶」",
        "「今天一定要匯，不然就來不及了」",
    ),
    checks_title="匯款前，可以先這樣確認",
    checks=(
        "用你自己查到的電話（不是對方給的）聯絡對方確認",
        "先問家人或朋友的意見",
    ),
)

_RENTAL_WORDS = ("租", "房", "訂金", "押金")
_SHOPPING_WORDS = ("網拍", "網購", "二手", "購物", "拍賣", "門票", "票")
_INVESTMENT_WORDS = ("投資", "保證金", "出金", "獲利", "入金")


def pick_guide(purpose: str) -> BlockGuide:
    """依轉帳用途挑說明：投資、租屋、網購，其他用一般說明。"""
    text = purpose or ""
    if any(w in text for w in _INVESTMENT_WORDS):
        return INVESTMENT
    if any(w in text for w in _RENTAL_WORDS):
        return RENTAL
    if any(w in text for w in _SHOPPING_WORDS):
        return SHOPPING
    return GENERIC
