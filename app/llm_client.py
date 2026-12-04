"""LLM 用戶端介面與 Mock Bedrock 用戶端（任務 7.4；需求 11.3、12.8、23.4）。

- LLMRequest：送給 LLM 的 system 指示、對話 messages、是否為貼上觸發。
- LLMResult：成功時帶 tool 輸入的原始 JSON 字串；失敗時帶錯誤種類。
- LLMClient：對話引擎只依賴這個 Protocol（analyze(request) -> LLMResult）。
- REPORT_ANALYSIS_TOOL：Converse API 的 toolSpec，強制輸出六個欄位。
- MockBedrockClient：依腳本回傳結果，所有測試與開發都用它；不連網路、不使用任何 AWS 套件。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol, Sequence, Union

from app.models import SCAM_TYPES

# 失敗種類：逾時、網路中斷、憑證問題、未設定（例如沒有 BEDROCK_MODEL_ID）
ERROR_TIMEOUT = "timeout"
ERROR_NETWORK = "network"
ERROR_CREDENTIAL = "credential"
ERROR_NOT_CONFIGURED = "not_configured"
ERROR_KINDS: tuple[str, ...] = (
    ERROR_TIMEOUT,
    ERROR_NETWORK,
    ERROR_CREDENTIAL,
    ERROR_NOT_CONFIGURED,
)

TOOL_NAME = "report_analysis"
ANALYSIS_FIELDS: tuple[str, ...] = (
    "reply",
    "scam_type",
    "stage",
    "guessed_next_step",
    "red_flags",
    "confidence",
)


@dataclass
class LLMRequest:
    """送給 LLM 的一次請求。

    messages 為 [{"role": "user" | "assistant", "content": "文字"}, ...]，
    第一則一定是 user（開場訊息放在 system 指示裡）。
    """

    system: str
    messages: list[dict[str, str]] = field(default_factory=list)
    is_paste: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "system": self.system,
            "messages": [
                {"role": str(m.get("role", "")), "content": str(m.get("content", ""))}
                for m in self.messages
            ],
            "is_paste": bool(self.is_paste),
        }

    def cache_key(self) -> str:
        """請求內容的雜湊，供快取使用（需求 21.5）。"""
        canonical = json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class LLMResult:
    """成功：raw_json 為 tool 輸入的原始 JSON 字串（內容可能壞掉，由對話引擎判斷）。
    失敗：error 為 ERROR_KINDS 之一。"""

    raw_json: Optional[str] = None
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None

    @classmethod
    def success(cls, raw_json: str) -> "LLMResult":
        return cls(raw_json=raw_json, error=None)

    @classmethod
    def failure(cls, kind: str) -> "LLMResult":
        if kind not in ERROR_KINDS:
            raise ValueError(f"未知的錯誤種類：{kind}")
        return cls(raw_json=None, error=kind)


class LLMClient(Protocol):
    def analyze(self, request: LLMRequest) -> LLMResult: ...


# Converse API 的 toolSpec：要求六個欄位，scam_type 以詐騙類型清單為 enum（需求 11.3）
REPORT_ANALYSIS_TOOL: dict[str, Any] = {
    "toolSpec": {
        "name": TOOL_NAME,
        "description": "回報要給使用者看的回覆，以及這一輪的防詐分析結果。每一輪都必須呼叫這個工具。",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "reply": {
                        "type": "string",
                        "description": "給使用者看的話：不超過 3 句、最多 1 個問句、站在使用者那邊、不指責",
                    },
                    "scam_type": {
                        "type": "string",
                        "enum": list(SCAM_TYPES),
                        "description": "最像的詐騙類型；沒有把握時填「不確定」",
                    },
                    "stage": {
                        "type": "string",
                        "description": "目前推測的詐騙階段",
                    },
                    "guessed_next_step": {
                        "type": "string",
                        "description": "推測對方接下來會要求的事；沒有把握時填空字串",
                    },
                    "red_flags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "從使用者回答中看到的徵兆",
                    },
                    "confidence": {
                        "type": "number",
                        "minimum": 0,
                        "maximum": 1,
                        "description": "對詐騙類型判斷的信心值，0.0 到 1.0",
                    },
                },
                "required": list(ANALYSIS_FIELDS),
            }
        },
    }
}


MockItem = Union[str, dict, LLMResult]
PasteResponder = Callable[[LLMRequest], MockItem]

# 情境 B 開發用腳本共用的猜測
DEMO_B_GUESS = "繳了保證金之後，對方通常還會再用稅金、解凍費等名目要你匯款"

# 貼上訊息命中 165 名單時，對話引擎只告訴 LLM 這個事實（需求 13.4），不送出 LINE ID 本身。
# 放在這裡讓對話引擎與 Mock 用戶端共用同一句話（conversation.py 會 import 這個模組）。
PASTE_HIT_FACT = "使用者貼上的訊息中有 LINE ID 命中 165 名單"


class MockBedrockClient:
    """依序回傳腳本內容的假用戶端（需求 23.4、12.8）。

    腳本每一筆可以是：
    - str：當成 tool 輸入的原始 JSON 字串回傳（可故意給壞 JSON 或缺欄位）
    - dict：先轉成 JSON 字串再回傳
    - LLMResult：原樣回傳（例如 MockBedrockClient.error("timeout")）
    腳本用完時重複最後一筆；空腳本一律回傳 not_configured。

    貼上訊息（request.is_paste）：
    - 有 paste_responder 時交給它依請求內容決定回應；
    - 否則有 paste_script 時依序取 paste_script；
    - 兩者都沒有時與使用者回覆共用 script（依總呼叫次數取，與先前行為相同）。
    有另外處理貼上訊息時，script 只依使用者回覆的次數往下走，貼上不會讓對話腳本錯位。
    """

    def __init__(
        self,
        script: Optional[Sequence[MockItem]] = None,
        paste_script: Optional[Sequence[MockItem]] = None,
        paste_responder: Optional[PasteResponder] = None,
    ) -> None:
        self.script: list[MockItem] = list(script or [])
        self.paste_script: list[MockItem] = list(paste_script or [])
        self.paste_responder = paste_responder
        self.requests: list[LLMRequest] = []
        self.calls = 0
        self.paste_calls = 0
        self._reply_calls = 0

    @staticmethod
    def error(kind: str) -> LLMResult:
        return LLMResult.failure(kind)

    @classmethod
    def always_error(cls, kind: str = ERROR_TIMEOUT) -> "MockBedrockClient":
        return cls([LLMResult.failure(kind)])

    @staticmethod
    def _to_result(item: MockItem) -> LLMResult:
        if isinstance(item, LLMResult):
            return item
        if isinstance(item, dict):
            return LLMResult.success(json.dumps(item, ensure_ascii=False))
        return LLMResult.success(str(item))

    @property
    def _separate_paste(self) -> bool:
        return self.paste_responder is not None or bool(self.paste_script)

    def analyze(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        total_index = self.calls
        self.calls += 1
        is_paste = bool(getattr(request, "is_paste", False))
        if is_paste:
            paste_index = self.paste_calls
            self.paste_calls += 1
            if self.paste_responder is not None:
                return self._to_result(self.paste_responder(request))
            if self.paste_script:
                item = self.paste_script[min(paste_index, len(self.paste_script) - 1)]
                return self._to_result(item)
            index = total_index
        else:
            reply_index = self._reply_calls
            self._reply_calls += 1
            index = reply_index if self._separate_paste else total_index
        if not self.script:
            return LLMResult.failure(ERROR_NOT_CONFIGURED)
        item = self.script[min(index, len(self.script) - 1)]
        return self._to_result(item)

    @classmethod
    def demo_script_b(cls) -> "MockBedrockClient":
        """情境 B 開發用預設腳本（任務 7.4）。

        第 1 輪判斷為假投資並說出猜測的下一步、問「他有跟你提過還要付其他費用嗎？」；
        第 2、3 輪延續同一判斷；第 4 輪引導使用者從三個大按鈕中選擇。
        """
        red_flags_1 = ["領回獲利前被要求先繳保證金"]
        red_flags_2 = red_flags_1 + ["對方催促在期限前匯款"]
        red_flags_3 = red_flags_2 + ["可能被要求對家人或銀行保密"]
        script: list[MockItem] = [
            {
                "reply": (
                    "謝謝你告訴我。「先繳保證金才能出金」是假投資很常見的說法，"
                    f"{DEMO_B_GUESS}。他有跟你提過還要付其他費用嗎？"
                ),
                "scam_type": "假投資",
                "stage": "要求保證金",
                "guessed_next_step": DEMO_B_GUESS,
                "red_flags": red_flags_1,
                "confidence": 0.82,
            },
            {
                "reply": (
                    "很多人繳了保證金之後，又被要求付稅金、解凍費，錢還是領不出來。"
                    "你願意先停下來確認，這很不容易。對方有叫你不要告訴家人或銀行嗎？"
                ),
                "scam_type": "假投資",
                "stage": "要求保證金",
                "guessed_next_step": DEMO_B_GUESS,
                "red_flags": red_flags_2,
                "confidence": 0.88,
            },
            {
                "reply": (
                    "被要求保密，也是這類情況常見的一步。"
                    "正常的投資平台，不會要你先匯一筆錢才能領回自己的錢。"
                    "要不要我幫你轉接反詐專員，現在就一起確認？"
                ),
                "scam_type": "假投資",
                "stage": "要求保證金",
                "guessed_next_step": DEMO_B_GUESS,
                "red_flags": red_flags_3,
                "confidence": 0.9,
            },
            {
                "reply": (
                    "這是你的錢，決定權在你。"
                    "你可以取消、按「轉接真人專員」請專員幫你確認、延後 24 小時，或撥打 165 問問看。"
                ),
                "scam_type": "假投資",
                "stage": "要求保證金",
                "guessed_next_step": DEMO_B_GUESS,
                "red_flags": red_flags_3,
                "confidence": 0.9,
            },
        ]
        return cls(script, paste_responder=_demo_b_paste_responder)


def _demo_b_paste_responder(request: LLMRequest) -> MockItem:
    """情境 B 貼上訊息的 Mock 回應：只依「是否命中 165」這個事實決定內容（任務 12.4）。

    對話引擎命中時會在送出的訊息裡加上 PASTE_HIT_FACT；Mock 看不到、也不需要 LINE ID 本身。
    """
    last = request.messages[-1]["content"] if request.messages else ""
    if PASTE_HIT_FACT in str(last) or PASTE_HIT_FACT in request.system:
        return {
            "reply": (
                "你貼的 LINE ID 已被 165 通報過。"
                "對方說要先匯保證金才能出金，這和很多假投資的說法一樣。"
                "要不要先轉接反詐專員，幫你一起確認？"
            ),
            "scam_type": "假投資",
            "stage": "要求保證金",
            "guessed_next_step": DEMO_B_GUESS,
            "red_flags": ["對方的 LINE ID 已被 165 通報過", "要求在期限前匯入保證金"],
            "confidence": 0.95,
        }
    return {
        "reply": (
            "謝謝你貼給我看。"
            "訊息裡如果有要你先付錢才能拿回錢的說法，要特別小心。"
            "對方有催你一定要在今天匯款嗎？"
        ),
        "scam_type": "假投資",
        "stage": "要求保證金",
        "guessed_next_step": DEMO_B_GUESS,
        "red_flags": ["對方傳來要求付款的訊息"],
        "confidence": 0.8,
    }
