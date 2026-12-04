"""PaySim 離線訓練腳本的測試（任務 14.1）。

不需要真的 PaySim 檔：缺檔時檢查下載說明與非 0 結束碼；
訓練路徑用暫存目錄裡的小型合成 CSV（環境沒有 LightGBM 時略過）。
"""

import math

import numpy as np
import pytest

import scripts.train_second_opinion as tso
from app.second_opinion import FEATURES, SecondOpinionModel


def test_missing_input_prints_download_help_and_exits_non_zero(tmp_path, capsys):
    code = tso.main(["--input", str(tmp_path / "PS_missing.csv")])
    assert code != 0
    err = capsys.readouterr().err
    assert "PaySim" in err
    assert "CC BY-SA 4.0" in err
    assert "data" in err and "raw" in err


def test_no_input_and_empty_raw_dir_exits_non_zero(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(tso, "RAW_DIR", str(tmp_path))
    (tmp_path / "165_line_ids_real.csv").write_text("line_id\nabc\n", encoding="utf-8")
    assert tso.find_input(None) is None  # 165 名單不會被當成 PaySim
    assert tso.main([]) == tso.EXIT_NO_DATA
    assert "PaySim" in capsys.readouterr().err


def test_find_input_picks_paysim_named_csv(tmp_path, monkeypatch):
    monkeypatch.setattr(tso, "RAW_DIR", str(tmp_path))
    target = tmp_path / "PS_20170101_log.csv"
    target.write_text("step\n", encoding="utf-8")
    assert tso.find_input(None) == str(target)


def test_auc_score():
    assert tso.auc_score([0, 0, 1, 1], [0.1, 0.4, 0.35, 0.8]) == pytest.approx(0.75)
    assert math.isnan(tso.auc_score([1, 1], [0.2, 0.3]))


def _synthetic_paysim(path, n=600, seed=3):
    import pandas as pd

    rng = np.random.default_rng(seed)
    types = rng.choice(["CASH_IN", "CASH_OUT", "DEBIT", "PAYMENT", "TRANSFER"], n)
    amount = rng.uniform(10, 50000, n).round(2)
    before = rng.uniform(0, 60000, n).round(2)
    after = np.maximum(0, before - amount).round(2)
    fraud = ((types == "TRANSFER") & (after == 0)).astype(int)
    fraud[:10] = 1
    df = pd.DataFrame(
        {
            "step": rng.integers(1, 744, n),
            "type": types,
            "amount": amount,
            "nameOrig": [f"C{i}" for i in range(n)],
            "oldbalanceOrg": before,
            "newbalanceOrig": after,
            "nameDest": [f"M{i}" for i in range(n)],
            "oldbalanceDest": 0.0,
            "newbalanceDest": 0.0,
            "isFraud": fraud,
            "isFlaggedFraud": 0,
        }
    )
    df.to_csv(path, index=False)


def test_train_on_small_synthetic_csv_and_load(tmp_path, capsys):
    try:
        import lightgbm  # noqa: F401
    except Exception as exc:
        pytest.skip(f"LightGBM 無法使用：{exc}")
    csv_path = tmp_path / "PS_synthetic_log.csv"
    _synthetic_paysim(csv_path)
    out = tmp_path / "models" / "second_opinion.txt"
    code = tso.main(["--input", str(csv_path), "--output", str(out), "--rounds", "5"])
    assert code == 0
    assert out.exists()
    printed = capsys.readouterr().out
    assert "AUC" in printed

    model = SecondOpinionModel(model_path=str(out))
    assert model.available(), model.detail
    assert list(model._booster.feature_name()) == list(FEATURES)


def test_bad_columns_exit_non_zero(tmp_path):
    try:
        import pandas  # noqa: F401
        import lightgbm  # noqa: F401
    except Exception as exc:
        pytest.skip(f"訓練套件無法使用：{exc}")
    bad = tmp_path / "PS_bad.csv"
    bad.write_text("a,b\n1,2\n", encoding="utf-8")
    assert tso.main(["--input", str(bad)]) == tso.EXIT_BAD_DATA
