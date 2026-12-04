"""模型第二意見（任務 14.2、14.5；需求 19）。

在筆電上以 PaySim（CC BY-SA 4.0）離線訓練的 LightGBM 模型，只在銀行後台面板顯示：
- 分數 0–100（詐欺機率乘 100 取整數），以與風險評分器相同的門檻換算 LOW／MEDIUM／HIGH；
- 依 pred_contrib 取絕對值最大的 3 個特徵（繁體中文名稱）；
- 「建議人工複查」只在風險等級與模型等級相差兩級（HIGH 對 LOW、LOW 對 HIGH）時出現；
  風險等級為 BLOCK 時略過比較。

模型第二意見不改變風險等級，也不影響任何流程（需求 19.2）。
模型檔不存在、LightGBM 無法載入或推論失敗時回傳 None／「模型未載入」狀態，絕不丟例外（需求 19.4）。
PaySim 資料與模型只在本機使用，不送進 Bedrock（需求 21.8）。

特徵只用 PaySim 具備、Demo 也能對應的欄位（需求 19.5）：交易類型、金額、來源帳戶轉帳前後餘額、
時間（PaySim 的 step 換算成一天中的小時）。收款方餘額欄位在 Demo 沒有對應資料，
訓練與推論都以缺值（NaN）填入，兩邊的特徵清單完全一致（FEATURES）。
"""

from __future__ import annotations

import math
import os
from datetime import datetime
from typing import Any, Optional, Sequence

from app.models import SecondOpinion
from app.risk_scorer import level_for_score

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_MODEL_PATH = os.path.join(ROOT, "models", "second_opinion.txt")
MODEL_PATH_ENV = "SECOND_OPINION_MODEL_PATH"

# PaySim 的交易類型與數字代碼（訓練與推論共用）
PAYSIM_TYPES: tuple[str, ...] = ("CASH_IN", "CASH_OUT", "DEBIT", "PAYMENT", "TRANSFER")
TYPE_CODES: dict[str, int] = {t: i for i, t in enumerate(PAYSIM_TYPES)}
DEMO_TYPE = "TRANSFER"  # Demo 的轉帳一律對應 PaySim 的 TRANSFER

# 特徵清單：順序即模型輸入欄位順序，訓練腳本與推論都用這一份
FEATURES: tuple[str, ...] = (
    "type_code",
    "amount",
    "oldbalanceOrg",
    "newbalanceOrig",
    "hour",
    "oldbalanceDest",
    "newbalanceDest",
)
FEATURE_LABELS: dict[str, str] = {
    "type_code": "交易類型",
    "amount": "轉帳金額",
    "oldbalanceOrg": "轉帳前餘額",
    "newbalanceOrig": "轉帳後餘額",
    "hour": "交易時段（小時）",
    "oldbalanceDest": "收款方轉帳前餘額（Demo 無資料）",
    "newbalanceDest": "收款方轉帳後餘額（Demo 無資料）",
}
# 訓練腳本從 PaySim CSV 讀取的欄位與標籤
PAYSIM_COLUMNS: tuple[str, ...] = (
    "step",
    "type",
    "amount",
    "oldbalanceOrg",
    "newbalanceOrig",
    "isFraud",
)
LABEL_COLUMN = "isFraud"

TOP_K = 3

# 狀態與後台文字
STATUS_LOADED = "已載入"
STATUS_NOT_LOADED = "模型未載入"
STATUS_FAILED = "推論失敗"
UNAVAILABLE_MESSAGE = "模型第二意見無法提供"
MANUAL_REVIEW_LABEL = "建議人工複查"
BLOCK_SKIP_NOTE = "風險等級為 BLOCK，略過規則與模型的比較"
NOTE = "只用 PaySim 具備的特徵（金額、餘額變化、交易類型與時間），只供參考，不改變風險等級"


def score_to_level(score: int) -> str:
    """模型分數 0–100 → LOW／MEDIUM／HIGH，與風險評分器同一組門檻（需求 19.7）。"""
    return level_for_score(int(score))


def needs_manual_review(risk_level: Optional[str], model_level: Optional[str]) -> bool:
    """只在 HIGH 對 LOW 或 LOW 對 HIGH 時為真；風險等級為 BLOCK 一律為假（需求 19.3、19.8–19.10）。"""
    if risk_level == "BLOCK" or risk_level is None or model_level is None:
        return False
    return {risk_level, model_level} == {"HIGH", "LOW"}


def feature_row(amount: float, balance_before: float, sim_time: Optional[datetime]) -> list[float]:
    """Demo 轉帳 → PaySim 特徵（順序同 FEATURES）。收款方餘額以缺值填入。"""
    amt = float(amount)
    before = float(balance_before)
    after = max(0.0, before - amt)
    hour = float(sim_time.hour) if sim_time is not None else 0.0
    nan = float("nan")
    return [float(TYPE_CODES[DEMO_TYPE]), amt, before, after, hour, nan, nan]


def paysim_to_features(df: Any) -> Any:
    """PaySim DataFrame → 特徵 DataFrame（欄位順序同 FEATURES）。訓練腳本使用。

    step 是從模擬開始算起的小時數，取 step % 24 當作一天中的小時，對應 Demo 的模擬時間小時。
    收款方餘額欄位訓練時也填缺值，讓訓練與推論的特徵完全一致。
    """
    import pandas as pd  # 只有訓練時才需要 pandas

    out = pd.DataFrame(
        {
            "type_code": df["type"].map(TYPE_CODES).astype(float),
            "amount": df["amount"].astype(float),
            "oldbalanceOrg": df["oldbalanceOrg"].astype(float),
            "newbalanceOrig": df["newbalanceOrig"].astype(float),
            "hour": (df["step"].astype(int) % 24).astype(float),
            "oldbalanceDest": float("nan"),
            "newbalanceDest": float("nan"),
        }
    )
    return out[list(FEATURES)]


def _resolve_path(model_path: Optional[str]) -> str:
    if model_path:
        return model_path
    return os.environ.get(MODEL_PATH_ENV) or DEFAULT_MODEL_PATH


class SecondOpinionModel:
    """載入 LightGBM 模型檔並推論。任何失敗都不丟例外。

    booster：直接注入已訓練的 Booster 或測試用的假物件（需有 predict(X, pred_contrib=False)），
    注入時不讀檔案。
    """

    def __init__(
        self,
        model_path: Optional[str] = None,
        booster: Any = None,
        autoload: bool = True,
    ) -> None:
        self.model_path = _resolve_path(model_path)
        self._booster = booster
        self.status = STATUS_LOADED if booster is not None else STATUS_NOT_LOADED
        self.detail: Optional[str] = None if booster is not None else "尚未載入模型檔"
        self.last_error: Optional[str] = None
        if booster is None and autoload:
            self.load()

    # -- 載入 ---------------------------------------------------------------

    def load(self) -> bool:
        path = self.model_path
        self._booster = None
        self.status = STATUS_NOT_LOADED
        if not os.path.exists(path):
            self.detail = f"找不到模型檔 {path}；請先執行 scripts/train_second_opinion.py"
            return False
        try:
            import lightgbm as lgb  # 延後載入：沒有 LightGBM 時 app 照常啟動

            booster = lgb.Booster(model_file=path)
        except Exception as exc:  # 檔案壞掉、版本不符、DLL 載入失敗都走這裡
            self.detail = f"無法載入模型檔 {path}（{type(exc).__name__}）"
            return False
        try:
            names = list(booster.feature_name())
        except Exception:
            names = []
        if names and names != list(FEATURES):
            self.detail = "模型的特徵清單與程式不一致，請用 scripts/train_second_opinion.py 重新訓練"
            return False
        self._booster = booster
        self.status = STATUS_LOADED
        self.detail = None
        return True

    def available(self) -> bool:
        return self._booster is not None

    def label(self) -> str:
        """啟動時印出的說明。"""
        if self.available():
            return f"模型第二意見：{STATUS_LOADED}（{self.model_path}）"
        return f"模型第二意見：{STATUS_NOT_LOADED}（{self.detail}）"

    # -- 推論 ---------------------------------------------------------------

    def _predict_row(self, row: Sequence[float]) -> tuple[float, list[float]]:
        import numpy as np

        x = np.array([list(row)], dtype=float)
        prob = float(np.ravel(np.asarray(self._booster.predict(x)))[0])
        contrib = np.ravel(np.asarray(self._booster.predict(x, pred_contrib=True), dtype=float))
        feats = [float(v) for v in contrib[: len(FEATURES)]]
        if len(feats) != len(FEATURES):
            raise ValueError("pred_contrib 的長度與特徵清單不一致")
        return prob, feats

    def predict(
        self,
        transfer: Any,
        balance: float,
        sim_time: Optional[datetime],
        risk_level: Optional[str] = None,
    ) -> Optional[SecondOpinion]:
        """回傳 SecondOpinion；模型不可用或推論失敗時回傳 None（不丟例外）。

        transfer 只用到 amount；balance 是轉帳前餘額；sim_time 是模擬時間（只取小時）。
        """
        if not self.available():
            return None
        try:
            amount = getattr(transfer, "amount", transfer)
            prob, feats = self._predict_row(feature_row(amount, balance, sim_time))
            if math.isnan(prob) or math.isinf(prob):
                raise ValueError("模型輸出不是有效的機率")
            score = int(round(min(1.0, max(0.0, prob)) * 100))
            level = score_to_level(score)
            order = sorted(range(len(FEATURES)), key=lambda i: (-abs(feats[i]), i))[:TOP_K]
            top = [(FEATURE_LABELS[FEATURES[i]], round(feats[i], 4)) for i in order]
            self.last_error = None
            return SecondOpinion(
                score=score,
                level=level,
                top_features=top,
                needs_manual_review=needs_manual_review(risk_level, level),
            )
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}"
            return None


def unavailable_payload(
    status: str = STATUS_NOT_LOADED,
    detail: Optional[str] = None,
    risk_level: Optional[str] = None,
) -> dict[str, Any]:
    return {
        "available": False,
        "status": status,
        "message": UNAVAILABLE_MESSAGE,
        "detail": detail,
        "score": None,
        "level": None,
        "top_features": [],
        "needs_manual_review": False,
        "manual_review_label": None,
        "risk_level": risk_level,
        "comparison_skipped": risk_level == "BLOCK",
        "comparison_note": BLOCK_SKIP_NOTE if risk_level == "BLOCK" else None,
        "features_used": [FEATURE_LABELS[f] for f in FEATURES],
        "note": NOTE,
    }


def second_opinion_payload(
    model: Optional[SecondOpinionModel],
    transfer: Any,
    balance: float,
    sim_time: Optional[datetime],
    risk_level: Optional[str],
) -> dict[str, Any]:
    """後台面板用的模型第二意見（一定回傳 dict，絕不丟例外）。"""
    if model is None:
        return unavailable_payload(detail="沒有設定模型第二意見", risk_level=risk_level)
    try:
        if not model.available():
            return unavailable_payload(model.status, model.detail, risk_level)
        op = model.predict(transfer, balance, sim_time, risk_level)
    except Exception as exc:  # pragma: no cover - predict 本身已攔下例外
        return unavailable_payload(STATUS_FAILED, type(exc).__name__, risk_level)
    if op is None:
        return unavailable_payload(STATUS_FAILED, f"推論時發生錯誤（{model.last_error}）", risk_level)
    payload = unavailable_payload(STATUS_LOADED, None, risk_level)
    payload.update(
        {
            "available": True,
            "message": None,
            "score": op.score,
            "level": op.level,
            "top_features": [{"name": name, "contribution": value} for name, value in op.top_features],
            "needs_manual_review": op.needs_manual_review,
            "manual_review_label": MANUAL_REVIEW_LABEL if op.needs_manual_review else None,
        }
    )
    return payload
