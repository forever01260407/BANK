"""真實 Bedrock 用戶端包裝（任務 9.1；需求 5.6、12.2、12.3、21、23.1）。

- ResilientLLMClient：包住任何 `converse_fn(LLMRequest) -> LLMResult`，負責
  節流（相鄰請求開始時間至少 1.2 秒）、timeout／network 的指數退避重試（最多重試 2 次，
  合計最多 3 次請求）、每則訊息 20 秒總時間上限、以請求內容雜湊快取成功結果。
  時間一律用注入的 monotonic／sleep（真實經過時間），與 SimClock 無關。
- BedrockLLMClient：呼叫 bedrock-runtime 的 Converse API（us-west-2，模型 ID 讀
  BEDROCK_MODEL_ID），以 tool use 強制輸出 report_analysis 的六個欄位。
  AWS 用戶端只在第一次真的要送請求時才建立；沒有模型 ID 或金鑰時直接回報失敗、不送請求。
  金鑰只從環境變數讀取，不寫進程式或日誌。

測試一律注入假的 converse_fn 與假的時鐘，不建立真實的 AWS 用戶端。
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Callable, Mapping, Optional

from app.llm_client import (
    ERROR_CREDENTIAL,
    ERROR_NETWORK,
    ERROR_NOT_CONFIGURED,
    ERROR_TIMEOUT,
    REPORT_ANALYSIS_TOOL,
    TOOL_NAME,
    LLMRequest,
    LLMResult,
)

BEDROCK_REGION = "us-west-2"
BEARER_TOKEN_ENV = "AWS_BEARER_TOKEN_BEDROCK"  # Bedrock API 金鑰（主控台「短期 API 金鑰」）
MIN_INTERVAL_S = 1.2  # 相鄰兩次請求開始時間的最小間隔（需求 21.3）
PER_ATTEMPT_TIMEOUT_S = 10  # 每次請求的連線與讀取逾時（需求 21.10）
MAX_RETRIES = 2  # 每則訊息最多重試 2 次，合計最多 3 次請求（需求 21.4、21.12）
TOTAL_BUDGET_S = 20.0  # 每則訊息的請求加重試累計上限（需求 21.11）
BACKOFF_BASE_S = 1.0  # 指數退避：1 秒、2 秒
THROTTLE_MARGIN_S = 0.001  # 補足間隔時多等 1 毫秒，避免浮點誤差讓間隔略小於 1.2 秒

RETRYABLE_ERRORS = frozenset({ERROR_TIMEOUT, ERROR_NETWORK})

ConverseFn = Callable[[LLMRequest], LLMResult]


class ResilientLLMClient:
    """節流、重試、總時間上限與快取（需求 21.3–21.5、21.9、21.11、21.12）。"""

    def __init__(
        self,
        converse_fn: ConverseFn,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        *,
        min_interval: float = MIN_INTERVAL_S,
        max_retries: int = MAX_RETRIES,
        total_budget: float = TOTAL_BUDGET_S,
        backoff_base: float = BACKOFF_BASE_S,
    ) -> None:
        self._converse = converse_fn
        self._monotonic = monotonic
        self._sleep = sleep
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.total_budget = total_budget
        self.backoff_base = backoff_base
        self._last_start: Optional[float] = None
        self._cache: dict[str, LLMResult] = {}
        # 供測試與除錯：每次真的送出請求的開始時間（monotonic）
        self.request_starts: list[float] = []
        self.last_attempts = 0

    @property
    def request_count(self) -> int:
        return len(self.request_starts)

    def _throttle(self) -> None:
        if self._last_start is None:
            return
        for _ in range(5):
            remaining = self.min_interval - (self._monotonic() - self._last_start)
            if remaining <= 0:
                return
            self._sleep(remaining + THROTTLE_MARGIN_S)

    def _elapsed(self, start: float) -> float:
        return self._monotonic() - start

    def analyze(self, request: LLMRequest) -> LLMResult:
        key = request.cache_key()
        cached = self._cache.get(key)
        if cached is not None:
            self.last_attempts = 0
            return cached

        start = self._monotonic()
        attempts = 0
        last: LLMResult = LLMResult.failure(ERROR_TIMEOUT)
        max_attempts = 1 + max(0, self.max_retries)

        while attempts < max_attempts:
            if attempts > 0:
                backoff = self.backoff_base * (2 ** (attempts - 1))
                if self._elapsed(start) + backoff >= self.total_budget:
                    break
                self._sleep(backoff)
            self._throttle()
            if self._elapsed(start) >= self.total_budget:
                break

            self._last_start = self._monotonic()
            self.request_starts.append(self._last_start)
            attempts += 1
            try:
                result = self._converse(request)
            except Exception:  # converse_fn 不該丟例外；萬一丟了視為網路錯誤
                result = LLMResult.failure(ERROR_NETWORK)
            if not isinstance(result, LLMResult):
                result = LLMResult.failure(ERROR_NETWORK)

            if result.ok:
                self._cache[key] = result
                self.last_attempts = attempts
                return result

            last = result
            if result.error not in RETRYABLE_ERRORS:
                break
            if self._elapsed(start) >= self.total_budget:
                break

        self.last_attempts = attempts
        return last


# --- Bedrock Converse ---------------------------------------------------------

_CREDENTIAL_CODES = frozenset(
    {
        "ExpiredTokenException",
        "ExpiredToken",
        "UnrecognizedClientException",
        "InvalidSignatureException",
        "InvalidClientTokenId",
        "SignatureDoesNotMatch",
        "AccessDeniedException",
    }
)
_TIMEOUT_CODES = frozenset({"ModelTimeoutException", "RequestTimeout", "RequestTimeoutException"})
_NOT_CONFIGURED_CODES = frozenset({"ValidationException", "ResourceNotFoundException"})


def classify_exception(exc: BaseException) -> str:
    """把 Converse 呼叫丟出的例外轉成錯誤種類。"""
    try:
        from botocore import exceptions as bce  # 只在需要分類時才載入
    except ImportError:  # pragma: no cover
        bce = None

    if bce is not None:
        if isinstance(exc, (bce.ReadTimeoutError, bce.ConnectTimeoutError)):
            return ERROR_TIMEOUT
        if isinstance(exc, (bce.NoCredentialsError, bce.PartialCredentialsError)):
            return ERROR_CREDENTIAL
        if isinstance(exc, bce.ClientError):
            response = getattr(exc, "response", None) or {}
            code = str((response.get("Error") or {}).get("Code", ""))
            if code in _CREDENTIAL_CODES:
                return ERROR_CREDENTIAL
            if code in _TIMEOUT_CODES:
                return ERROR_TIMEOUT
            if code in _NOT_CONFIGURED_CODES:
                return ERROR_NOT_CONFIGURED
            return ERROR_NETWORK
        if isinstance(exc, bce.ConnectionError):
            return ERROR_NETWORK
    if isinstance(exc, TimeoutError):
        return ERROR_TIMEOUT
    return ERROR_NETWORK


def extract_tool_input(response: Any) -> Optional[str]:
    """從 Converse 回應取出 report_analysis 的 toolUse.input（轉成 JSON 字串）。"""
    if not isinstance(response, dict):
        return None
    message = (response.get("output") or {}).get("message") or {}
    content = message.get("content") or []
    for block in content:
        if isinstance(block, dict) and isinstance(block.get("toolUse"), dict):
            tool_input = block["toolUse"].get("input")
            if isinstance(tool_input, str):
                return tool_input
            return json.dumps(tool_input, ensure_ascii=False)
    for block in content:
        if isinstance(block, dict) and isinstance(block.get("text"), str):
            return block["text"]
    return None


class BedrockLLMClient:
    """bedrock-runtime Converse API 的薄包裝；重試與節流由 ResilientLLMClient 負責。

    converse_fn：可注入與 bedrock-runtime client.converse 相同簽名（關鍵字參數、回傳 dict）
    的假函式。沒有注入時，第一次送請求才建立真實的 AWS 用戶端。
    """

    def __init__(
        self,
        converse_fn: Optional[Callable[..., Any]] = None,
        env: Optional[Mapping[str, str]] = None,
        model_id: Optional[str] = None,
        region: str = BEDROCK_REGION,
    ) -> None:
        self._env: Mapping[str, str] = os.environ if env is None else env
        raw_model = model_id if model_id is not None else self._env.get("BEDROCK_MODEL_ID", "")
        self.model_id: Optional[str] = (raw_model or "").strip() or None
        self.region = region
        self._converse_fn = converse_fn
        self.sent_requests = 0

    def is_configured(self) -> bool:
        return self.model_id is not None

    def _env_value(self, name: str) -> str:
        return (self._env.get(name, "") or "").strip()

    def has_bearer_token(self) -> bool:
        """Bedrock API 金鑰（短期或長期），放在環境變數 AWS_BEARER_TOKEN_BEDROCK。"""
        return bool(self._env_value(BEARER_TOKEN_ENV))

    def has_credentials(self) -> bool:
        if self.has_bearer_token():
            return True
        return bool(self._env_value("AWS_ACCESS_KEY_ID") and self._env_value("AWS_SECRET_ACCESS_KEY"))

    def _get_converse_fn(self) -> Callable[..., Any]:
        if self._converse_fn is None:
            import boto3
            from botocore.config import Config

            session_kwargs: dict[str, Any] = {"region_name": self.region}
            if self.has_bearer_token():
                # botocore 只從行程的環境變數讀 Bedrock API 金鑰；env 是注入的對照表時補進去。
                # 金鑰本身不印出、不寫進任何檔案。
                if not os.environ.get(BEARER_TOKEN_ENV):
                    os.environ[BEARER_TOKEN_ENV] = self._env_value(BEARER_TOKEN_ENV)
            else:
                session_kwargs["aws_access_key_id"] = self._env_value("AWS_ACCESS_KEY_ID")
                session_kwargs["aws_secret_access_key"] = self._env_value("AWS_SECRET_ACCESS_KEY")
                token = self._env_value("AWS_SESSION_TOKEN")
                if token:
                    session_kwargs["aws_session_token"] = token
            session = boto3.Session(**session_kwargs)
            client = session.client(
                "bedrock-runtime",
                region_name=self.region,
                config=Config(
                    connect_timeout=PER_ATTEMPT_TIMEOUT_S,
                    read_timeout=PER_ATTEMPT_TIMEOUT_S,
                    retries={"total_max_attempts": 1},  # 關掉內建重試，由上一層控制次數
                ),
            )
            self._converse_fn = client.converse
        return self._converse_fn

    def build_request_kwargs(self, request: LLMRequest) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "modelId": self.model_id,
            "messages": [
                {"role": m["role"], "content": [{"text": m["content"]}]}
                for m in request.messages
            ],
            "toolConfig": {
                "tools": [REPORT_ANALYSIS_TOOL],
                "toolChoice": {"tool": {"name": TOOL_NAME}},
            },
            "inferenceConfig": {"maxTokens": 800},
        }
        if request.system:
            kwargs["system"] = [{"text": request.system}]
        return kwargs

    def analyze(self, request: LLMRequest) -> LLMResult:
        if not self.model_id:
            return LLMResult.failure(ERROR_NOT_CONFIGURED)
        if not self.has_credentials():
            return LLMResult.failure(ERROR_CREDENTIAL)
        try:
            fn = self._get_converse_fn()
        except Exception as exc:  # 不印出例外內容，避免任何敏感資訊進日誌
            print(f"[警告] 無法建立 Bedrock 用戶端：{type(exc).__name__}")
            return LLMResult.failure(ERROR_NOT_CONFIGURED)

        kwargs = self.build_request_kwargs(request)
        self.sent_requests += 1
        try:
            response = fn(**kwargs)
        except Exception as exc:
            kind = classify_exception(exc)
            print(f"[警告] Bedrock 請求失敗：{type(exc).__name__}（{kind}）")
            return LLMResult.failure(kind)

        raw = extract_tool_input(response)
        return LLMResult.success(raw if raw is not None else "")
