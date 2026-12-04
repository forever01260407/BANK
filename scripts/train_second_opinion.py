"""離線訓練模型第二意見（任務 14.1；需求 19.1、19.5、19.6）。

用法：
    python scripts/train_second_opinion.py --input data/raw/<PaySim 檔名>.csv

- 只在筆電上執行；PaySim 原始檔放 data/raw/（不進 git、不上傳 AWS）。
- 特徵清單與 app/second_opinion.py 的 FEATURES 完全一致（交易類型、金額、來源帳戶轉帳前後餘額、
  step 換算的小時；收款方餘額欄位訓練與推論都填缺值）。
- 固定亂數種子；訓練後輸出 models/second_opinion.txt（不進 git），並印出驗證集 AUC 供參考。
- 找不到 PaySim 檔案時印出下載說明，以非 0 結束碼離開。
"""

from __future__ import annotations

import argparse
import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.second_opinion import (  # noqa: E402
    DEFAULT_MODEL_PATH,
    FEATURES,
    LABEL_COLUMN,
    PAYSIM_COLUMNS,
    paysim_to_features,
)

SEED = 42
RAW_DIR = os.path.join(ROOT, "data", "raw")

EXIT_OK = 0
EXIT_NO_DATA = 2
EXIT_NO_LIBS = 3
EXIT_BAD_DATA = 4

DOWNLOAD_HELP = f"""\
找不到 PaySim 資料檔，無法訓練模型第二意見。

請手動下載 PaySim（Kaggle：Synthetic Financial Datasets For Fraud Detection，
作者 Edgar Lopez-Rojas；授權 CC BY-SA 4.0）：
  1. 登入 Kaggle，搜尋「PaySim」或「Synthetic Financial Datasets For Fraud Detection」
     （資料集頁面通常是 https://www.kaggle.com/datasets/ealaxi/paysim1 ，下載前請在頁面上確認授權）。
  2. 下載並解壓縮，得到一個 CSV（檔名類似 PS_2017...._log.csv，約數百 MB）。
  3. 放到 {RAW_DIR}（這個資料夾已被 .gitignore 排除，不會進 git；也不要上傳到 AWS）。
  4. 再執行一次：
       python scripts/train_second_opinion.py --input data/raw/<檔名>.csv

CSV 需要的欄位：{', '.join(PAYSIM_COLUMNS)}
沒有模型檔時，app 會在後台顯示「模型第二意見無法提供」，四筆情境照常跑完。"""


def find_input(path_arg: str | None) -> str | None:
    """--input 有給就用它；沒給時在 data/raw/ 找檔名含 paysim 或 PS_ 的 CSV。"""
    if path_arg:
        return path_arg if os.path.isfile(path_arg) else None
    candidates = []
    for p in sorted(glob.glob(os.path.join(RAW_DIR, "*.csv"))):
        name = os.path.basename(p).lower()
        if "paysim" in name or name.startswith("ps_"):
            candidates.append(p)
    return candidates[0] if candidates else None


def auc_score(y_true, y_score) -> float:
    """以排名計算 AUC（同分取平均名次）；只有一種標籤時回傳 NaN。不需要 scikit-learn。"""
    import numpy as np
    import pandas as pd

    y = np.asarray(y_true, dtype=int)
    s = np.asarray(y_score, dtype=float)
    n_pos = int(y.sum())
    n_neg = int(len(y) - n_pos)
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    ranks = pd.Series(s).rank(method="average").to_numpy()
    return float((ranks[y == 1].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))


def train(df, seed: int = SEED, rounds: int = 200, valid_frac: float = 0.2):
    """訓練並回傳（booster, 驗證集 AUC）。df 為含 PAYSIM_COLUMNS 的 PaySim DataFrame。"""
    import lightgbm as lgb
    import numpy as np

    X = paysim_to_features(df).to_numpy(dtype=float)
    y = df[LABEL_COLUMN].astype(int).to_numpy()

    rng = np.random.default_rng(seed)
    order = rng.permutation(len(y))
    n_valid = int(len(y) * valid_frac)
    valid_idx, train_idx = order[:n_valid], order[n_valid:]

    params = {
        "objective": "binary",
        "learning_rate": 0.1,
        "num_leaves": 31,
        "min_data_in_leaf": 50,
        "seed": seed,
        "bagging_seed": seed,
        "feature_fraction_seed": seed,
        "data_random_seed": seed,
        "deterministic": True,
        "force_row_wise": True,
        "verbose": -1,
    }
    train_set = lgb.Dataset(X[train_idx], label=y[train_idx], feature_name=list(FEATURES))
    booster = lgb.train(params, train_set, num_boost_round=rounds)

    auc = float("nan")
    if n_valid > 0:
        auc = auc_score(y[valid_idx], booster.predict(X[valid_idx]))
    return booster, auc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="以 PaySim 離線訓練模型第二意見（LightGBM）")
    parser.add_argument("--input", help="PaySim CSV 路徑（預設在 data/raw/ 找）")
    parser.add_argument("--output", default=DEFAULT_MODEL_PATH, help="模型輸出路徑")
    parser.add_argument("--seed", type=int, default=SEED, help="亂數種子（預設 42）")
    parser.add_argument("--rounds", type=int, default=200, help="boosting 輪數")
    parser.add_argument("--valid-frac", type=float, default=0.2, help="驗證集比例")
    parser.add_argument(
        "--sample-frac", type=float, default=1.0, help="只取部分資料加快訓練（0–1，預設全部）"
    )
    args = parser.parse_args(argv)

    path = find_input(args.input)
    if path is None:
        if args.input:
            print(f"找不到檔案：{args.input}\n", file=sys.stderr)
        print(DOWNLOAD_HELP, file=sys.stderr)
        return EXIT_NO_DATA

    try:
        import lightgbm  # noqa: F401
        import numpy  # noqa: F401
        import pandas as pd
    except Exception as exc:
        print(f"缺少訓練用套件（{exc}）。請先執行 pip install -r requirements.txt", file=sys.stderr)
        return EXIT_NO_LIBS

    print(f"讀取 PaySim：{path}")
    try:
        df = pd.read_csv(path, usecols=list(PAYSIM_COLUMNS))
    except ValueError as exc:
        print(f"CSV 欄位不符（需要 {', '.join(PAYSIM_COLUMNS)}）：{exc}", file=sys.stderr)
        return EXIT_BAD_DATA
    if 0 < args.sample_frac < 1:
        df = df.sample(frac=args.sample_frac, random_state=args.seed)
    if df.empty or df[LABEL_COLUMN].nunique() < 2:
        print("資料筆數不足，或 isFraud 只有一種值，無法訓練。", file=sys.stderr)
        return EXIT_BAD_DATA
    print(f"筆數：{len(df):,}（詐欺 {int(df[LABEL_COLUMN].sum()):,} 筆）；特徵：{', '.join(FEATURES)}")

    booster, auc = train(df, seed=args.seed, rounds=args.rounds, valid_frac=args.valid_frac)
    auc_text = "無法計算（驗證集只有一種標籤）" if auc != auc else f"{auc:.4f}"
    print(f"驗證集 AUC（僅供參考）：{auc_text}")

    out_dir = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(out_dir, exist_ok=True)
    booster.save_model(args.output)
    print(f"已輸出模型：{args.output}（models/ 已被 .gitignore 排除，不要 commit）")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
