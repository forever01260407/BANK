# Implementation Plan: 轉帳前詐騙守門員（pre-transfer-fraud-gatekeeper）

## Overview

依 design.md 以 Python 3.11+、FastAPI、單頁 HTML + 原生 JavaScript 實作。順序依 kickoff.md 與 context.md 第 16 節，以「最快讓 A、B、C、D 四筆情境從頭跑到尾」為優先：

1. 任務 1–6：程式庫骨架與安全設定，接著做一條最薄的直通路徑（資料、風險評分、最小 API、最小手機畫面與情境按鈕），讓 A、C、D 先跑通。
2. 任務 7–8：用 Mock Bedrock 用戶端讓 B 的一分鐘對話跑通。
3. 任務 9：包裝真實 Bedrock 用戶端（節流、重試、快取）。
4. 任務 10–11：延後 24 小時、撥打 165、專員關懷電話、快轉與 48 小時自動取消。
5. 任務 12：貼上訊息與 165 LINE ID 比對。
6. 任務 13：銀行後台面板完整化。
7. 任務 14：LightGBM 模型第二意見（筆電離線訓練、模型缺失時的退路）。
8. 任務 15–17：稽核完整化、正式劇本庫、README 與介面收尾。
9. 任務 18–19：以 Mock 跑完四筆情境的最終檢查點，以及真實 Bedrock 的手動彩排。

每個任務都標註負責人（context.md 第 15 節）與手動驗證方式。所有自動化測試用 pytest + Hypothesis，一律注入 `MockBedrockClient`，不呼叫真實 Bedrock。

### 建議的檔案結構

```
app/        main.py, session.py, models.py, sim_clock.py, data_store.py, scenarios.py,
            risk_scorer.py, audit.py, playbook.py, llm_client.py, bedrock_client.py,
            conversation.py, line_id.py, delay.py, second_opinion.py
static/     index.html, style.css, app.js
scripts/    check_secrets.py, generate_data.py, train_second_opinion.py
data/       accounts.json, transactions.json, watchlist.json, 165_line_ids.csv, scam_playbook.json
data/raw/   真實 165 名單 CSV、PaySim 原始檔（不進 git）
models/     second_opinion.txt（不進 git）
logs/       audit.jsonl（不進 git）
tests/      conftest.py、流程與單元測試；tests/properties/ 每條 Property 一個檔案
```

### 負責人一覽

| 負責人 | 任務 |
| --- | --- |
| 永恆 | 6、8、11、18、19（整體驗收、AWS 登入、CloudShell 查模型 ID） |
| 茂杰 | 1.x、4.x、5.x、7.13–7.15、10.x、12.8–12.10、13.x、14.5、15.x、17.1–17.3 |
| 佑軍 | 2.x、3.x、7.1–7.12、9.x、16.2、17.4 |
| 佑軍（負責人待確認） | 12.2–12.7（165 比對）、14.1–14.4（LightGBM） |
| 佑堂（人工任務，可改派） | 12.1、16.1 |

## Tasks

- [x] 1. 建立程式庫骨架與安全設定
  - [x] 1.1 初始化 git、`.gitignore`、`.env.example` 與專案骨架
    - 執行 `git init`；建立 `app/`、`static/`、`scripts/`、`data/`、`data/raw/`、`models/`、`tests/`、`tests/properties/` 目錄
    - `.gitignore` 至少包含：`.env`、`logs/`、`data/raw/`（真實 165 名單 CSV 與 PaySim 原始檔都放這裡）、`models/`、`__pycache__/`、`.venv/`、`.pytest_cache/`、`.hypothesis/`
    - `.env.example`：`AWS_REGION=us-west-2`、`BEDROCK_MODEL_ID=`（待 CloudShell 確認）、`LLM_BACKEND=mock`、`AWS_ACCESS_KEY_ID=`、`AWS_SECRET_ACCESS_KEY=`、`AWS_SESSION_TOKEN=`，金鑰欄位一律留空
    - `requirements.txt`：fastapi、uvicorn、httpx、boto3、lightgbm、numpy、pandas、pytest、hypothesis
    - `pytest.ini` 設定測試路徑；`tests/conftest.py` 加 autouse fixture：強制 `LLM_BACKEND=mock`，並把 `boto3.client` 與 `boto3.Session` monkeypatch 成丟出例外，任何測試嘗試連線真實 Bedrock 就失敗；註冊 Hypothesis profile（`max_examples=100`）
    - 負責人：茂杰
    - 手動驗證：（1）建立內容為 `TEST=1` 的 `.env`，執行 `git status`，`.env` 不出現；（2）執行 `git check-ignore -v .env logs/audit.jsonl data/raw/paysim.csv data/raw/165_line_ids_real.csv models/second_opinion.txt`，每個路徑都印出對應規則；（3）`pip install -r requirements.txt` 成功；（4）`pytest -q` 可執行，顯示 no tests ran
    - _Requirements: 23.1, 23.2, 23.4, 23.6, 19.6, 22.6_

  - [x] 1.2 撰寫金鑰檢查腳本 `scripts/check_secrets.py`
    - 掃描 `git ls-files` 列出的檔案，找 AWS 金鑰樣式（`AKIA`／`ASIA` 開頭加 16 個大寫英數字、`aws_secret_access_key` 後接非空值）
    - 檢查 `.env` 沒有被 git 追蹤；發現問題時印出檔名與行號並以非 0 結束碼離開，沒問題時印「未發現金鑰」
    - 負責人：茂杰
    - 手動驗證：（1）執行 `python scripts/check_secrets.py`，看到「未發現金鑰」；（2）暫時建立一個含「`AKIA` 加 16 個大寫英數字」假字串的檔案並 `git add`，再執行一次，腳本指出該檔案並回傳非 0；（3）`git rm --cached` 並刪除該暫存檔
    - _Requirements: 23.2, 23.3_

  - [x]* 1.3 撰寫程式庫安全檢查的單元測試
    - 檔案：`tests/test_repo_safety.py`；驗證 `.gitignore` 含 `.env`、`logs/`、`data/raw/`、`models/`；驗證 `.env.example` 的金鑰欄位都是空值；在暫存目錄建立假金鑰檔（假字串在執行時才組出，原始碼中不出現完整樣式），驗證檢查腳本能抓到
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/test_repo_safety.py -q`，全部通過
    - _Requirements: 23.2, 23.3_

- [x] 2. 建立資料模型、模擬時鐘與四筆情境的合成資料
  - [x] 2.1 定義資料模型與模擬時鐘
    - `app/models.py`：依 design.md「Data Models」建立 `ScoringContext`、`RiskResult`、`Transfer`、`DelayedTransfer`、`LLMAnalysis`、`SecondOpinion`、`AuditEvent` 的 dataclass；常數 `SCAM_TYPES`（假投資、假交友投資、假檢警、解除分期、網購、不確定）、`LEVELS`、轉帳狀態（已送出、已取消、延後中、已擋下）
    - `app/sim_clock.py`：`SimClock.now()`、`set()`、`advance()`；整個 app 只從這裡取「目前時間」，不呼叫 `datetime.now()`
    - 負責人：佑軍
    - 手動驗證：Python REPL 建立 `SimClock`，`set` 一個時間後 `advance(timedelta(hours=24))`，`now()` 正好晚 24 小時；執行 `git grep -n "datetime.now" -- app/`，沒有結果
    - _Requirements: 5.1, 5.4, 7.1_

  - [x] 2.2 撰寫合成資料產生腳本並產生四筆情境資料
    - `scripts/generate_data.py` 產生 `data/accounts.json`、`data/transactions.json`、`data/watchlist.json`，數值依 design.md「四筆情境的背景數值與試算」與「Data Models」：小陳餘額 48,000、90 天中位數 12,000；王阿姨餘額 158,000、中位數 3,000；`landlord_001`（開戶 420 天、400 天前設為約定）、`mentor_acc`（開戶 20 天、3 天前設為約定）、`seller_777`（開戶 180 天、近 24 小時 14 個不同的人匯入）、`scam_landlord`（列入警示帳戶名單）
    - `transactions.json` 放小陳轉給 `landlord_001` 的多筆房租歷史；B、C、D 的收款帳號沒有歷史紀錄
    - 只用明顯是假的名稱與帳號代碼，不含真實個資或真實銀行名稱；若產生額外背景資料，使用固定亂數種子
    - 負責人：佑軍
    - 手動驗證：執行 `python scripts/generate_data.py`，打開三個 JSON 檔確認上述數值都在；再執行一次，`git diff data/` 沒有變化
    - _Requirements: 22.1, 22.2, 22.4, 2.2, 3.2_

  - [x] 2.3 實作本機資料載入 `app/data_store.py`
    - 讀取三個 JSON 檔；檔案不存在或無法解析時丟出指出檔名的錯誤，讓後端啟動就失敗，不用錯誤資料跑 Demo
    - 提供 `build_scoring_context(user_id, to_account, amount, purpose, sim_time, call_on)`：組出是否第一次轉給此收款人、約定帳戶新增天數、近 7 天新增約定帳戶數、90 天中位數、餘額、收款帳戶開戶天數、近 24 小時不同匯款人數、是否在警示帳戶名單
    - 負責人：佑軍
    - 手動驗證：REPL 對 `scam_landlord` 建立 context，看到在名單上；對 `landlord_001` 看到不是第一次轉帳；把 `data/watchlist.json` 暫時改名後載入，看到指出該檔名的錯誤，再改回來
    - _Requirements: 22.3_

  - [x] 2.4 實作情境預設 `app/scenarios.py`
    - 定義 A、B、C、D 四組預設：目前使用者、模擬時間（A：某月 1 號 10:00；B：23:00；C：14:30；D：11:00）、表單內容（收款帳號、金額、用途）、「模擬：通話中」開關（B 開啟；A、C、D 關閉）
    - 負責人：佑軍
    - 手動驗證：REPL 執行 `from app.scenarios import SCENARIOS; print(SCENARIOS["B"])`，看到王阿姨、23:00、`mentor_acc`、150000、用途「投資」、通話開啟
    - _Requirements: 1.1, 2.1, 3.1, 4.1, 5.2, 5.3, 6.3, 6.9, 6.10_

- [x] 3. 實作風險評分器
  - [x] 3.1 實作 `app/risk_scorer.py` 的規則表與分流門檻
    - 先查警示帳戶名單：命中就回傳 `level=BLOCK`，`reasons` 第一條為「收款帳號命中警示帳戶名單」（排序時視為最高優先），分數仍照規則計算供後台參考
    - 否則依 design.md 規則表 R1–R10 逐條判斷（R3 依倍數分級 8／15／25；R5 深夜為 23:00 含至 06:00 不含）；每條命中規則依 design.md 的理由範本產生帶具體數字的繁體中文理由，金額用千分位
    - `score = min(100, 權重總和)`；門檻 LOW 0–29、MEDIUM 30–59、HIGH 60–100；`reasons` 與 `hit_rules` 依貢獻由高到低排序，同分依規則代碼順序，確保結果固定
    - 只讀 `ScoringContext`，不讀真實時鐘、不做 I/O
    - 負責人：佑軍
    - 手動驗證：REPL 對 A、B、C、D 的預設建立 context 並呼叫 `RiskScorer().score(...)`：A 為 0 分 LOW；B 為 100 分 HIGH，第一條理由含「50 倍」；C 為 35 分 MEDIUM，兩條理由；D 為 BLOCK
    - _Requirements: 4.2, 4.5, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.10, 7.11_

  - [x] 3.2 撰寫四筆情境的評分單元測試
    - 檔案：`tests/test_scoring_scenarios.py`；A：LOW、沒有理由；B：HIGH，理由含「餘額幾乎歸零（只剩 8,000 元）」「50 倍」「開戶僅 20 天」；C：MEDIUM、35 分、恰好兩條理由（第一次轉帳、近 24 小時 14 個不同的人匯入），不是 HIGH；D：BLOCK，理由含「收款帳號命中警示帳戶名單」
    - 這是四筆情境的驗收基準，不標為選做
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/test_scoring_scenarios.py -v`，4 個情境都通過
    - _Requirements: 1.2, 2.3, 2.4, 3.3, 3.4, 4.2, 4.5_

  - [x]* 3.3 撰寫 Property 1 的 property-based 測試
    - **Property 1: 評分只依模擬時間且具決定性**
    - **Validates: Requirements 5.1, 5.5, 7.11**
    - 檔案：`tests/properties/test_p01_scoring_deterministic.py`；以 Hypothesis 產生 `ScoringContext`（模擬時間涵蓋 23:00、06:00 邊界），同一輸入呼叫兩次，中間 monkeypatch 真實時鐘前進，結果相同
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p01_scoring_deterministic.py -q`，通過

  - [x]* 3.4 撰寫 Property 2 的 property-based 測試
    - **Property 2: 分數值域**
    - **Validates: Requirements 7.10**
    - 檔案：`tests/properties/test_p02_score_range.py`；任意 `ScoringContext` 的 `score` 都在 0–100
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p02_score_range.py -q`，通過

  - [x]* 3.5 撰寫 Property 3 的 property-based 測試
    - **Property 3: 單調性**
    - **Validates: Requirements 7.12**
    - 檔案：`tests/properties/test_p03_monotonic.py`；產生未命中名單的基準 context，挑一項未命中的特徵改成命中、其他欄位不變，分數不降
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p03_monotonic.py -q`，通過

  - [x]* 3.6 撰寫 Property 4 的 property-based 測試
    - **Property 4: 命中名單恆為 BLOCK**
    - **Validates: Requirements 4.2, 7.7, 7.13**
    - 檔案：`tests/properties/test_p04_watchlist_block.py`；收款帳號在名單上時，任意改變其他欄位，`level` 都是 BLOCK
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p04_watchlist_block.py -q`，通過

  - [x]* 3.7 撰寫 Property 5 的 property-based 測試
    - **Property 5: 理由依貢獻排序**
    - **Validates: Requirements 7.5**
    - 檔案：`tests/properties/test_p05_reasons_sorted.py`；把 `hit_rules` 對應回權重，序列非遞增
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p05_reasons_sorted.py -q`，通過

  - [x]* 3.8 撰寫 Property 6 的 property-based 測試
    - **Property 6: 中高風險至少一條理由**
    - **Validates: Requirements 7.6**
    - 檔案：`tests/properties/test_p06_reasons_nonempty.py`；`level` 為 MEDIUM 或 HIGH 時 `reasons` 至少一條
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p06_reasons_nonempty.py -q`，通過

- [x] 4. 實作稽核紀錄器
  - [x] 4.1 實作 `app/audit.py` 的 `AuditLogger`
    - `write(event)`：把 `AuditEvent` 序列化為單行 JSON（`ensure_ascii=False`），以 append 模式寫入 `logs/audit.jsonl`；目錄不存在就先建立；事件時間取自 `SimClock`
    - 寫入失敗只印警告、不丟例外（Demo 不中斷）；提供 `from_json_line(line)` 還原為 `AuditEvent`；檔案路徑可注入，測試用暫存目錄
    - 負責人：茂杰
    - 手動驗證：REPL 寫入兩筆事件，打開 `logs/audit.jsonl` 看到兩行，每行都是完整 JSON，中文直接可讀，時間是模擬時間而不是現在時間
    - _Requirements: 20.1, 20.4, 20.5, 20.6, 20.7_

  - [x]* 4.2 撰寫 Property 19 的 property-based 測試
    - **Property 19: 稽核事件 JSON 往返**
    - **Validates: Requirements 20.5**
    - 檔案：`tests/properties/test_p19_audit_roundtrip.py`；任意 `AuditEvent` 序列化為一行再 `from_json_line`，得到等價事件
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/properties/test_p19_audit_roundtrip.py -q`，通過

  - [x]* 4.3 撰寫 Property 20 的 property-based 測試
    - **Property 20: 每行稽核可單獨解析**
    - **Validates: Requirements 20.6**
    - 檔案：`tests/properties/test_p20_audit_lines_parse.py`；寫入任意事件序列（含換行、引號等特殊字元）後，每一行都能單獨 `json.loads`
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/properties/test_p20_audit_lines_parse.py -q`，通過

  - [x]* 4.4 撰寫 Property 21 的 property-based 測試
    - **Property 21: 附加寫入保留原有內容**
    - **Validates: Requirements 20.7**
    - 檔案：`tests/properties/test_p21_audit_append.py`；已有內容的檔案再寫入 N 筆，原有每行不變、總行數加 N
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/properties/test_p21_audit_append.py -q`，通過

- [x] 5. 建立最小 API 與手機畫面，讓 A、C、D 跑通
  - [x] 5.1 實作 `app/session.py` 與 `app/main.py` 的最小 API
    - `SessionState`：目前使用者、`SimClock`、表單內容、通話開關、目前轉帳與 `RiskResult`、目前手機畫面代碼；載入情境時整個重設（見 Notes 待確認 4）
    - 端點：`POST /api/scenario/{id}`（設使用者、模擬時間、表單、通話開關，回傳表單內容）、`POST /api/demo/call-toggle`、`POST /api/transfer/confirm`（收表單內容，評分後分流：LOW → 已送出、成功畫面；MEDIUM → 提示卡；HIGH → 暫停並回傳「一分鐘對話」畫面代碼，開場訊息在任務 7.13 接上；BLOCK → 已擋下、擋下畫面）、`POST /api/conversation/decision`（本任務先支援提示卡的「取消轉帳」「仍要轉帳」，以及擋下畫面的「撥打 165」：回傳模擬撥號畫面，狀態維持已擋下）、`GET /api/state`
    - 以 `StaticFiles` 提供 `static/`；金額不是正整數或收款帳號空白時回 400 與繁體中文錯誤訊息，不進入評分
    - 每個改變狀態的端點回傳前寫一筆稽核（評分事件含分數、等級、理由、是否進入對話、轉帳狀態）
    - 負責人：茂杰
    - 手動驗證：自行在終端機執行 `uvicorn app.main:app --port 8000`，開 `http://127.0.0.1:8000/docs`：`scenario/A` → `transfer/confirm` 得到 LOW、已送出；`scenario/C` → `transfer/confirm` 得到 MEDIUM 與兩條理由，decision「取消轉帳」後為已取消；`scenario/D` → `transfer/confirm` 得到 BLOCK、已擋下；每一步 `logs/audit.jsonl` 都多一行
    - _Requirements: 1.1, 1.2, 1.4, 3.6, 3.7, 4.2, 4.4, 5.2, 5.3, 6.3, 6.5, 7.1, 8.1, 8.3, 9.3, 9.4, 9.5, 14.1, 14.4, 14.6_

  - [x] 5.2 實作最小前端：手機外框、Demo 控制列與後台面板雛形
    - `static/index.html`、`static/style.css`、`static/app.js`（原生 JS，不用框架）：同一頁並排 Demo 控制列、手機外框、銀行後台面板；銀行名稱用「示範銀行」
    - 手機畫面：轉帳表單（收款帳號、金額、用途、「確認轉帳」）、成功畫面、中風險提示卡（標題「收款帳戶異常」、列出所有理由、主要按鈕「取消轉帳」、次要按鈕「仍要轉帳」）、已取消畫面、擋下畫面（「這個帳戶已被通報為警示帳戶」、「撥打 165」，沒有任何送出操作）、模擬撥號畫面（電話圖示、「正在撥打 165 反詐騙諮詢專線」、「結束通話」後回到目前狀態對應的畫面）
    - Demo 控制列：情境 A／B／C／D 按鈕（帶入使用者、模擬時間、表單，並同步通話開關）、「模擬：通話中」開關、目前使用者與模擬時間
    - 後台面板雛形：分數、等級、命中規則、理由、轉帳狀態；每 1 秒輪詢 `GET /api/state`
    - 所有介面文字為繁體中文
    - 負責人：茂杰
    - 手動驗證：uvicorn 啟動後開 `http://127.0.0.1:8000/`：（1）按「情境 A」→「確認轉帳」，手機直接出現成功畫面，後台顯示 0 分、LOW；（2）按「情境 C」→「確認轉帳」，出現「收款帳戶異常」提示卡與兩條理由，按「仍要轉帳」出現成功畫面；再跑一次按「取消轉帳」出現已取消畫面；（3）按「情境 D」→「確認轉帳」，出現擋下畫面且沒有送出按鈕，按「撥打 165」出現模擬撥號畫面，按「結束通話」回到擋下畫面；（4）按「情境 B」時「模擬：通話中」自動打開，按「情境 A」時自動關閉
    - _Requirements: 1.3, 1.5, 3.5, 4.3, 6.1, 6.2, 6.3, 6.4, 6.9, 6.10, 8.2, 9.1, 9.3, 9.4, 10.15, 10.16, 10.17, 14.2, 14.3, 14.5, 18.1, 18.2, 24.1, 24.2, 24.3, 24.4, 24.5, 24.6_

  - [x] 5.3 撰寫 A、C、D 的 API 流程測試
    - 檔案：`tests/test_flow_acd.py`，用 FastAPI `TestClient` 與暫存稽核檔；A：LOW → 已送出，稽核有一筆 LOW、未進入對話、已送出；C：MEDIUM、兩條理由，「取消轉帳」→ 已取消、「仍要轉帳」→ 已送出，稽核記錄使用者選擇；D：BLOCK → 已擋下，「撥打 165」後仍為已擋下
    - 這是 A、C、D 的驗收基準，不標為選做
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/test_flow_acd.py -v`，全部通過
    - _Requirements: 1.2, 1.4, 3.3, 3.6, 3.7, 3.8, 4.2, 4.4, 8.1, 8.3, 9.5, 14.1, 14.6_

- [x] 6. 檢查點：A、C、D 從頭到尾跑通
  - Ensure all tests pass, ask the user if questions arise.（確認 `pytest -q` 全部通過，有疑問先問團隊。）
  - 負責人：永恆（整體驗收），茂杰在 Demo 機操作
  - 手動驗證：在 Demo 機重做任務 5.2 的四個步驟；執行 `python scripts/check_secrets.py`，顯示「未發現金鑰」

- [x] 7. 建立劇本庫、Mock Bedrock 用戶端與對話引擎，讓 B 的對話跑通
  - [x] 7.1 建立占位劇本庫與 `app/playbook.py` 劇本庫載入器
    - `data/scam_playbook.json`：1–2 筆與 context.md 第 11 節相同格式的占位資料，至少含「假投資」：階段含「小額獲利」「要求保證金」；`next_step_predictions` 含「老師說要先繳保證金才能出金 → 繳了之後還會再以稅金、解凍費等名目要求匯款」；`guard_questions` 至少 3 題；內容自寫，不含人名、電話、帳號、真實網址
    - `PlaybookLoader.load(path)`：驗證必要欄位（`scam_type`、`source_url`、`stages[]` 的 `order`／`name`／`what_happens`／`typical_phrases`／`red_flags`／`evidence`、`next_step_predictions[]` 的 `when`／`predict`／`evidence`、`guard_questions`），且 `scam_type` 屬於 `SCAM_TYPES`；錯誤時丟出指出欄位名稱與第幾筆劇本（含 `scam_type`）的訊息
    - `PlaybookLoader.dump(entries)`：輸出 context.md 第 11 節格式 JSON
    - 負責人：佑軍
    - 手動驗證：REPL 執行 `PlaybookLoader().load("data/scam_playbook.json")` 成功；複製一份並刪掉某筆的 `guard_questions` 再載入，錯誤訊息指出 `guard_questions` 與該筆的 `scam_type`
    - _Requirements: 11.4, 22.7, 22.8, 22.9, 22.10_

  - [x]* 7.2 撰寫 Property 24 的 property-based 測試
    - **Property 24: 劇本資料結構 JSON 往返**
    - **Validates: Requirements 22.11**
    - 檔案：`tests/properties/test_p24_playbook_roundtrip.py`；任意有效劇本資料結構 `dump` 後再 `load`，得到等價結構
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p24_playbook_roundtrip.py -q`，通過

  - [x]* 7.3 撰寫劇本庫載入器的單元測試
    - 檔案：`tests/test_playbook_loader.py`；缺欄位、型別錯誤、`scam_type` 不在清單時，錯誤訊息指出欄位與所在劇本
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/test_playbook_loader.py -q`，通過
    - _Requirements: 22.9_

  - [x] 7.4 實作 `app/llm_client.py`：LLM 用戶端介面與 Mock Bedrock 用戶端
    - `LLMRequest`（system 指示、messages、是否為貼上觸發）、`LLMResult`（成功時帶 tool 輸入的原始 JSON 字串；失敗時帶錯誤種類 `timeout`／`network`／`credential`／`not_configured`）、`LLMClient` Protocol（`analyze(request) -> LLMResult`）
    - `REPORT_ANALYSIS_TOOL`：Converse API 的 `toolSpec`，名稱 `report_analysis`，input schema 要求六個欄位，`scam_type` 以 `SCAM_TYPES` 為 enum
    - `MockBedrockClient(script)`：依序回傳腳本中的原始 JSON 字串（可故意給壞 JSON 或缺欄位）或錯誤，腳本用完時重複最後一筆；記錄收到的每個 `LLMRequest` 與呼叫次數；不 import boto3、不連網路
    - `MockBedrockClient.demo_script_b()`：B 開發用預設腳本。第 1 輪 `scam_type=假投資`、`guessed_next_step` 為「繳了保證金之後，對方通常還會再用稅金、解凍費等名目要你匯款」，`reply` 說出這個猜測並問「他有跟你提過還要付其他費用嗎？」；後續輪次延續同一判斷；第 4 輪引導從三個大按鈕中選擇
    - 負責人：佑軍
    - 手動驗證：REPL 建立 `MockBedrockClient.demo_script_b()`，連續呼叫 `analyze` 4 次，`reply` 內容依序合理、呼叫次數為 4；執行 `git grep -n boto3 -- app/llm_client.py`，沒有結果
    - _Requirements: 2.6, 11.3, 12.8, 23.4_

  - [x] 7.5 實作 `app/conversation.py` 第一部分：開場、解析、正規化與截斷
    - `opening_message(risk)`：固定模板、不呼叫 LLM，依序為「這是你的錢，決定權在你。」、`risk.reasons[0]`、反教戰提問「現在有人在電話或 LINE 上指導你操作嗎？」；不出現「你被騙了」等指責字眼
    - `parse_analysis(raw_json)`：無法解析或缺少六欄位任一個時回傳「無效」；`normalize(analysis)`：`scam_type` 不在 `SCAM_TYPES` 改為「不確定」，`confidence` 夾在 0.0–1.0，具冪等性
    - `split_sentences(text)` 與 `truncate_reply(text, 3)`：以「。」「！」「？」「!」「?」為句界，連續標點視為同一邊界，結尾沒有標點的剩餘文字也算一句；回傳原文開頭的連續部分，原文不超過 3 句時原樣回傳
    - 負責人：佑軍
    - 手動驗證：REPL 執行 `truncate_reply("一。二！三？四。", 3)` 得到 `"一。二！三？"`；`normalize` 一個 `scam_type="投資詐騙"`、`confidence=1.7` 的結果，得到「不確定」與 1.0；用 B 的評分結果呼叫 `opening_message`，印出含「決定權在你」與「50 倍」的開場
    - _Requirements: 10.2, 10.3, 10.12, 11.10, 11.12, 11.13, 11.16, 11.17, 12.1_

  - [x]* 7.6 撰寫 Property 7 的 property-based 測試
    - **Property 7: 分析結果 JSON 往返**
    - **Validates: Requirements 11.11**
    - 檔案：`tests/properties/test_p07_analysis_roundtrip.py`；任意有效 `LLMAnalysis` 序列化為 JSON 再 `parse_analysis`＋`normalize`，得到等價結果
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p07_analysis_roundtrip.py -q`，通過

  - [x]* 7.7 撰寫 Property 8 的 property-based 測試
    - **Property 8: 正規化合法且冪等**
    - **Validates: Requirements 11.10, 11.12, 11.16, 12.13**
    - 檔案：`tests/properties/test_p08_normalize.py`；任意 `scam_type` 字串與任意浮點數 `confidence`（含 0.0、1.0、負數、大於 1），正規化後合法，再正規化一次不變
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p08_normalize.py -q`，通過

  - [x]* 7.8 撰寫 Property 9 的 property-based 測試
    - **Property 9: 回覆截斷為前綴且不超過 3 句**
    - **Validates: Requirements 11.13, 11.17**
    - 檔案：`tests/properties/test_p09_truncate.py`；任意文字（含空字串、連續標點、無標點）截斷結果是原文前綴且不超過 3 句；原文不超過 3 句時與原文相同
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p09_truncate.py -q`，通過

  - [x] 7.9 實作 `app/conversation.py` 第二部分：`ConversationEngine.reply()` 與備援回覆
    - 建立送給 LLM 的 system 指示：以 context.md 第 10 節的 system prompt 為起點，放入詐騙劇本庫 JSON 作為判斷詐騙類型與猜下一步的依據，要求每則 `reply` 不超過 3 句、最多 1 個問句、站在使用者那邊、不指責、不假裝知道 LINE 內容；第 4 輪加上「引導使用者從取消、延後 24 小時、撥打 165 中選擇」
    - `reply(user_text)`：每則使用者回覆呼叫 LLM 用戶端一次 → 解析 → 正規化 → 截斷；成功時更新目前詐騙類型與猜測的下一步（只採非空白的 `guessed_next_step`）；輪次加 1，滿 4 輪後拒絕新的使用者回覆
    - 備援：LLM 失敗、解析失敗、缺欄位、`not_configured` 或 `credential` 時，取目前詐騙類型在劇本庫中本場未用過的第一個 `guard_questions`；類型為「不確定」或已用完時，依序取本場未用過的通用問題（模板至少 4 題）；同場不重複；第 4 輪的備援回覆在問題後附固定引導句（見 Notes 待確認 2）；備援也算一輪、標記 `is_fallback=True`、不產生猜測的下一步
    - 每輪回傳：顯示用 `reply`、分析結果（或 None）、`is_fallback`、目前輪次、是否已滿 4 輪
    - 只在使用者送出時呼叫 LLM，沒有任何迴圈或背景排程
    - 負責人：佑軍
    - 手動驗證：REPL 以 B 的評分結果建立 `ConversationEngine(MockBedrockClient.demo_script_b(), playbook)`，呼叫 `reply("是老師叫我先繳保證金")`，看到猜「稅金、解凍費」的回覆、輪次 1；換成每次都回傳 `timeout` 的 Mock，連續回覆 4 次，看到 4 則不重複的備援問題，第 4 則帶引導句，第 5 次被拒絕
    - _Requirements: 2.6, 2.17, 10.12, 11.1, 11.2, 11.4, 11.7, 11.8, 12.1, 12.2, 12.3, 12.4, 12.9, 12.10, 12.11, 12.12, 12.13, 21.6, 21.7_

  - [x]* 7.10 撰寫 Property 10 的 property-based 測試
    - **Property 10: 任一 Bedrock 錯誤都走備援且對話可操作**
    - **Validates: Requirements 12.2, 12.8**
    - 檔案：`tests/properties/test_p10_fallback_on_errors.py`；從「壞 JSON、缺欄位、timeout、network、credential」任意組合產生 Mock 腳本，每則回覆都得到非空的備援 `reply`，輪次正確增加，未滿 4 輪前仍可回覆
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p10_fallback_on_errors.py -q`，通過

  - [x]* 7.11 撰寫 Property 11 的 property-based 測試
    - **Property 11: 同場備援問題不重複**
    - **Validates: Requirements 12.12**
    - 檔案：`tests/properties/test_p11_fallback_unique.py`；任意成功／失敗交錯的 Mock 腳本與任意目前詐騙類型，同場使用過的 `guard_questions` 與通用問題沒有重複
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p11_fallback_unique.py -q`，通過

  - [x]* 7.12 撰寫對話引擎的單元測試
    - 檔案：`tests/test_conversation_engine.py`；開場時 Mock 呼叫次數為 0；第 4 輪回覆引導決定且之後拒絕回覆；備援先用劇本 `guard_questions` 依序取、用完改用通用問題；`scam_type` 越界時照常顯示 `reply` 且類型為「不確定」
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/test_conversation_engine.py -q`，通過
    - _Requirements: 10.2, 11.8, 12.4, 12.9, 12.13_

  - [x] 7.13 把對話引擎接進 API
    - `POST /api/transfer/confirm` 等級為 HIGH 時建立 `ConversationEngine` 並回傳開場訊息（不呼叫 LLM），稽核寫入「進入對話」
    - 新增 `POST /api/conversation/reply`：執行一輪對話，稽核寫入該輪分析結果、是否備援、輪次
    - `POST /api/conversation/decision` 擴充 HIGH：「取消」→ 已取消；「我已確認，仍要轉帳」→ 回傳再確認畫面；「確認送出」→ 已送出；「返回」→ 回到一分鐘對話
    - LLM 用戶端工廠：`LLM_BACKEND` 未設定或為 `mock` 時用 `MockBedrockClient.demo_script_b()`（Bedrock 分支在任務 9.2 接上）；啟動時在終端機印出目前使用的用戶端
    - `GET /api/state` 加上對話紀錄與每輪分析結果
    - 負責人：茂杰
    - 手動驗證：uvicorn 啟動後在 `/docs` 依序呼叫 `scenario/B`、`transfer/confirm`（回應含「決定權在你」的開場）、`conversation/reply`（回應含猜測的下一步），`GET /api/state` 看到 `scam_type=假投資`；再呼叫 decision「我已確認，仍要轉帳」→「確認送出」，狀態為已送出
    - _Requirements: 2.5, 10.1, 10.2, 10.7, 10.8, 10.9, 10.10, 11.1, 11.5, 11.6, 21.6, 23.4, 23.5_

  - [x] 7.14 實作前端一分鐘對話視窗
    - 對話視窗：開場訊息、對話泡泡、可自由輸入的對話框與送出鍵；等待回應時顯示「輸入中」
    - 底部固定三個大按鈕「取消」「延後 24 小時」「撥打 165」，從開場起就顯示；下方小連結「我已確認，仍要轉帳」→ 再確認畫面（「確認送出」「返回」）；「延後 24 小時」「撥打 165」的後續畫面在任務 10.5 接上
    - 第 4 輪回覆顯示後停用對話框並顯示「請從下方按鈕選擇」，三個大按鈕與小連結仍可點按
    - Demo 控制列加入 1–2 個非「老師」訊息的建議回覆按鈕（台詞見 Notes 待確認 3），點了只填入對話框，按送出才送
    - 後台面板顯示每輪的詐騙類型、階段、猜測的下一步（沒有時顯示「無」）、紅旗、信心值與「備援回覆」標記
    - 負責人：茂杰
    - 手動驗證：開網頁按「情境 B」→「確認轉帳」：（1）立刻看到開場訊息與底部三個大按鈕；（2）按建議回覆按鈕，文字只出現在對話框，按送出後先看到「輸入中」再看到回覆；（3）後台出現「假投資」與猜測的下一步；（4）送滿 4 輪後對話框變灰並顯示「請從下方按鈕選擇」，按「取消」出現已取消畫面
    - _Requirements: 2.5, 2.6, 2.7, 6.6, 6.7, 6.12, 6.13, 10.4, 10.5, 10.7, 10.9, 10.10, 11.5, 11.6, 11.9, 11.14, 11.15, 12.5, 12.6, 18.3, 18.8_

  - [x]* 7.15 撰寫 B 對話段的 API 流程測試
    - 檔案：`tests/test_flow_b_conversation.py`；確認轉帳 → HIGH → 開場（Mock 呼叫 0 次）→ 4 輪回覆（Mock 呼叫 4 次）→ 第 5 次被拒絕；以每次都失敗的 Mock 再跑一次，全程是備援且仍可「我已確認，仍要轉帳」→「確認送出」
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/test_flow_b_conversation.py -q`，通過
    - _Requirements: 2.3, 2.5, 2.6, 2.17, 10.2, 10.8, 11.2, 12.8_

- [x] 8. 檢查點：B 的一分鐘對話以 Mock 跑通
  - Ensure all tests pass, ask the user if questions arise.（確認 `pytest -q` 全部通過，有疑問先問團隊。）
  - 負責人：永恆（整體驗收），茂杰在 Demo 機操作
  - 手動驗證：不設 `LLM_BACKEND` 啟動 uvicorn，在網頁跑「情境 B」→「確認轉帳」→ 回覆 1 次，手機出現猜「稅金、解凍費」的回覆，後台出現「假投資」；再跑一次 A、C、D，結果與檢查點 6 相同

- [x] 9. 包裝真實 Bedrock 用戶端（節流、重試、快取）
  - [x] 9.1 實作 `app/bedrock_client.py`
    - `ResilientLLMClient(converse_fn, monotonic, sleep)`：相鄰兩次請求的開始時間至少間隔 1.2 秒（不足時 `sleep` 補足）；`timeout`／`network` 失敗以指數退避重試，每則訊息最多重試 2 次（合計最多 3 次請求）；`credential`／`not_configured` 不重試；同一則訊息累計超過 20 秒就停止並回報失敗；以請求內容雜湊快取結果，相同內容直接回傳快取、不送新請求；時間一律用注入的 `monotonic`（真實經過時間），與 `SimClock` 無關
    - `BedrockLLMClient`：從環境變數 `AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY`、`AWS_SESSION_TOKEN` 建立 `boto3.Session`，再建立 `bedrock-runtime` client（`region_name="us-west-2"`，`Config(connect_timeout=10, read_timeout=10, retries={"total_max_attempts": 1})`，關掉 botocore 內建重試，由上一層控制次數）；`modelId` 讀 `BEDROCK_MODEL_ID`；`converse` 帶 `toolConfig={"tools": [REPORT_ANALYSIS_TOOL], "toolChoice": {"tool": {"name": "report_analysis"}}}`，從回應的 `toolUse.input` 取出 JSON 字串
    - `BEDROCK_MODEL_ID` 未設定或沒有金鑰環境變數時不送請求，直接回傳 `not_configured`／`credential`；金鑰不寫進程式或日誌
    - 負責人：佑軍
    - 手動驗證：REPL 以假的 `converse_fn`（前兩次丟逾時、第三次成功）與假時鐘建立 `ResilientLLMClient`，呼叫一次得到成功，`converse_fn` 被呼叫 3 次且每次間隔不小於 1.2 秒；同內容再呼叫一次，`converse_fn` 次數不變；不設 `BEDROCK_MODEL_ID` 時呼叫 `BedrockLLMClient`，立即得到 `not_configured`，沒有網路請求
    - _Requirements: 5.6, 12.2, 12.3, 21.1, 21.2, 21.3, 21.4, 21.5, 21.9, 21.10, 21.11, 21.12, 23.1_

  - [x] 9.2 在 API 的用戶端工廠接上 Bedrock 分支
    - `LLM_BACKEND=bedrock` 時建立 `ResilientLLMClient` 包住 `BedrockLLMClient`，整個 app 共用一個實例（使用者回覆與貼上訊息共用同一個 1.2 秒節流）；其他值一律用 Mock
    - 啟動時印出「LLM：Mock」或「LLM：Bedrock（us-west-2，模型 ID 已設定／未設定）」，不印出金鑰
    - 負責人：佑軍
    - 手動驗證：（1）不設 `LLM_BACKEND` 啟動 uvicorn，終端機顯示「LLM：Mock」；（2）設 `LLM_BACKEND=bedrock`、不設 `BEDROCK_MODEL_ID` 啟動，跑「情境 B」回覆一次，手機顯示備援問題、後台顯示「備援回覆」；（3）（選做，需永恆提供 AWS 登入）設好 `BEDROCK_MODEL_ID` 與金鑰環境變數，只送一則回覆，看到真的 AI 回覆就停止
    - _Requirements: 12.3, 13.14, 21.1, 21.2, 21.6, 23.4, 23.5_

  - [x]* 9.3 撰寫 Property 22 的 property-based 測試
    - **Property 22: 相鄰 Bedrock 請求間隔不小於 1.2 秒**
    - **Validates: Requirements 5.6, 21.3, 21.9**
    - 檔案：`tests/properties/test_p22_throttle.py`；注入假 `monotonic` 與假 `sleep`，任意呼叫間隔與成功／失敗序列，記錄的請求開始時間相鄰差都不小於 1.2 秒（不真的 sleep）
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p22_throttle.py -q`，數秒內通過

  - [x]* 9.4 撰寫 Property 23 的 property-based 測試
    - **Property 23: 同一則訊息最多送出 3 次 Bedrock 請求**
    - **Validates: Requirements 21.4, 21.11, 21.12**
    - 檔案：`tests/properties/test_p23_max_requests.py`；以 `MockBedrockClient` 當 `converse_fn`，任意失敗／成功序列與任意請求耗時，每則訊息的請求次數不超過 3
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/properties/test_p23_max_requests.py -q`，通過

  - [x]* 9.5 撰寫 Bedrock 用戶端的單元測試
    - 檔案：`tests/test_bedrock_client.py`；快取命中時不送新請求；累計超過 20 秒停止；`credential` 不重試；以假 `converse_fn` 檢查送出的參數含 `report_analysis` 的 `toolChoice` 與 `BEDROCK_MODEL_ID` 的值；未設定模型 ID 時不呼叫 `converse_fn`
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/test_bedrock_client.py -q`，通過
    - _Requirements: 12.3, 21.2, 21.5, 21.11_

- [x] 10. 實作延後 24 小時、撥打 165、專員關懷電話、快轉與 48 小時自動取消
  - [x] 10.1 實作 `app/delay.py` 的 `DelayManager`
    - `delay(transfer, reasons, scam_type, guessed_next_step)`：狀態改為延後中，確認時間 = 目前模擬時間 + 24 小時，自動取消時間 = + 48 小時
    - `call_165(transfer)`：延後中維持延後中且不改兩個時間；已擋下維持已擋下（從一分鐘對話或提示卡按「撥打 165」時，由 API 先呼叫 `delay`）
    - `cancel()`；`record_care_call(result)` 只接受「已接通、確認是詐騙」「已接通、使用者仍要轉帳」「未接通」三種，「已接通、確認是詐騙」維持延後中並設 `agent_confirmed_scam` 旗標
    - `check_due()`：模擬時間到達確認時間時回傳提問「這段時間，對方有沒有再要你付其他費用？」；`answer("有"／"沒有")`；`confirm_send()` 只在答「沒有」→「仍要轉帳」→ 再確認之後才送出；`tick_auto_cancel()`：模擬時間到達自動取消時間且沒有最後決定時改為已取消
    - 終態（已送出、已取消、已擋下）再操作時維持原狀態；每次狀態變更都寫稽核；時間只取自 `SimClock`
    - 負責人：茂杰
    - 手動驗證：REPL 建立一筆延後中轉帳，`advance(24 小時)` 後 `check_due()` 回傳提問；不回答再 `advance(24 小時)` 並 `tick_auto_cancel()`，狀態變為已取消；另一筆在答「沒有」前呼叫 `confirm_send()` 被拒絕，狀態仍為延後中
    - _Requirements: 5.4, 5.5, 15.1, 15.4, 15.6, 15.7, 15.9, 16.3, 16.5, 16.7, 17.1, 17.2, 17.3, 17.5, 17.6, 17.7, 17.8, 17.9_

  - [x]* 10.2 撰寫 Property 17 的 property-based 測試
    - **Property 17: 未經明確確認不會送出**
    - **Validates: Requirements 17.6, 17.9**
    - 檔案：`tests/properties/test_p17_never_auto_send.py`；任意長度的「快轉、`tick_auto_cancel`、撥打 165、答有」操作序列（不含明確確認送出），狀態只會是延後中或已取消；涵蓋剛好 48 小時的邊界
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/properties/test_p17_never_auto_send.py -q`，通過

  - [x] 10.3 接上延後、快轉與關懷電話的 API
    - `POST /api/conversation/decision` 擴充：一分鐘對話的「延後 24 小時」→ `delay`（帶入理由、目前詐騙類型、猜測的下一步）；一分鐘對話與中風險提示卡的「撥打 165」→ 先 `delay` 再回傳模擬撥號畫面；延後中畫面與 24 小時後確認畫面的「撥打 165」→ `call_165`，狀態與期限不變
    - 新增 `POST /api/delay/fast-forward`（`SimClock` 加 24 小時 → `tick_auto_cancel` → 到期就回傳 24 小時後確認提問）、`POST /api/delay/answer`（有／沒有，以及後續的取消、仍要轉帳、確認送出）、`POST /api/delay/cancel`、`POST /api/backoffice/care-call`（手機畫面切到來電驗證畫面）、`POST /api/backoffice/care-call/result`（只接受三種結果，沒有任何送出轉帳的參數）
    - `GET /api/state` 加上延後中清單（理由、詐騙類型、猜測的下一步，沒有時為「無」）、確認時間、自動取消時間、目前手機畫面代碼
    - 負責人：茂杰
    - 手動驗證：`/docs` 依序呼叫 `scenario/B` → `transfer/confirm` → `conversation/reply` → decision「延後 24 小時」（延後中）→ `delay/fast-forward`（回應含「這段時間，對方有沒有再要你付其他費用？」）→ `delay/answer` 有 → 取消（已取消）；另跑一次只呼叫兩次 `fast-forward` 不回答，狀態變為已取消，不會變成已送出
    - _Requirements: 2.10, 2.12, 2.13, 2.14, 2.15, 5.4, 9.7, 10.11, 10.14, 15.1, 15.3, 15.4, 15.5, 15.9, 15.10, 16.1, 16.2, 16.3, 16.4, 16.5, 16.7, 17.1, 17.2, 17.3, 17.4, 17.5, 17.6_

  - [x]* 10.4 撰寫 Property 16 的 property-based 測試
    - **Property 16: 撥打 165 後狀態受限**
    - **Validates: Requirements 15.10**
    - 檔案：`tests/properties/test_p16_call165_status.py`；以 `TestClient` 隨機挑情境（B、C、D）與進入點（一分鐘對話、中風險提示卡、擋下畫面、24 小時後確認畫面），按「撥打 165」後狀態只會是延後中或已擋下
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/properties/test_p16_call165_status.py -q`，通過

  - [x] 10.5 實作延後相關的手機畫面與「快轉 24 小時」
    - 延後中畫面：保留猜測的下一步（例如「如果對方接下來要你再付稅金或解凍費，就是我們剛剛說的情況。」），沒有猜測時顯示安撫訊息；提供「取消這筆轉帳」與「撥打 165」
    - 中風險提示卡補上較小的「撥打 165」連結；一分鐘對話的「延後 24 小時」「撥打 165」接上 API；模擬撥號畫面按「結束通話」後回到延後中畫面
    - Demo 控制列加入「快轉 24 小時」按鈕
    - 24 小時後確認畫面：問「這段時間，對方有沒有再要你付其他費用？」並提供「有」「沒有」；答「有」→「這就是昨天猜到的下一步」與猜測內容（沒有猜測時改為安撫訊息），主要按鈕「取消」「撥打 165」；答「沒有」→「取消轉帳」「仍要轉帳」，仍要轉帳要再確認一次才送出
    - 48 小時自動取消後顯示已取消畫面，說明錢沒有轉出
    - 負責人：茂杰
    - 手動驗證：（1）按「情境 B」→ 確認 → 回覆一次 →「延後 24 小時」，延後中畫面保留稅金、解凍費的猜測；按「快轉 24 小時」出現提問，按「有」出現「這就是昨天猜到的下一步」，按「取消」出現已取消畫面；（2）按「情境 C」→ 確認 → 提示卡「撥打 165」→ 模擬撥號 →「結束通話」→ 延後中畫面顯示安撫訊息；（3）再按兩次「快轉 24 小時」不回答，出現自動取消畫面
    - _Requirements: 2.11, 2.13, 2.14, 2.15, 6.8, 9.2, 9.6, 9.7, 10.11, 10.13, 10.14, 10.17, 15.2, 15.3, 15.8, 17.1, 17.2, 17.3, 17.4, 17.10, 17.11_

  - [x] 10.6 實作延後中清單與專員關懷電話畫面
    - 後台延後中清單：每筆列出理由、詐騙類型、猜測的下一步（沒有時「無」）與「撥打關懷電話」按鈕
    - 按下後手機切到模擬來電驗證畫面（「示範銀行反詐專員正在來電，這通電話是真的」「銀行不會要你轉帳或提供密碼」）；後台出現「結束通話」與三個結果按鈕；後台沒有任何送出轉帳的按鈕
    - 記錄「已接通、確認是詐騙」後，手機延後中畫面顯示「專員已確認這很可能是詐騙」，主要按鈕為「取消轉帳」
    - 負責人：茂杰
    - 手動驗證：B 延後後，後台延後中清單出現該筆與「撥打關懷電話」；按下後手機顯示驗證畫面；後台按「已接通、確認是詐騙」，手機回到延後中畫面並顯示「專員已確認這很可能是詐騙」，狀態仍為延後中；確認後台找不到送出轉帳的按鈕
    - _Requirements: 2.12, 15.5, 16.1, 16.2, 16.3, 16.4, 16.6, 16.8, 18.7, 18.8_

  - [x] 10.7 撰寫 B 的完整 API 流程測試
    - 檔案：`tests/test_flow_b_full.py`，`TestClient` + `MockBedrockClient.demo_script_b()`：確認轉帳 → HIGH → 開場（Mock 呼叫 0 次）→ 回覆 → 有猜測的下一步 → 延後中 → 快轉 24 小時 → 答「有」→ 回應含「這就是昨天猜到的下一步」→ 取消 → 已取消；稽核事件依序為評分、進入對話、對話輪次、延後、快轉後的回答、取消
    - 以「每次都逾時」的 Mock 參數化再跑一次，全程走備援，延後、快轉、取消照常完成
    - 這是 B 的驗收基準，不標為選做（貼上步驟在任務 12.10 補上）
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/test_flow_b_full.py -v`，兩個參數化案例都通過
    - _Requirements: 2.3, 2.5, 2.6, 2.10, 2.13, 2.14, 2.15, 2.16, 2.17, 10.2_

  - [x]* 10.8 撰寫延後流程其他路徑的測試
    - 檔案：`tests/test_flow_delay.py`；48 小時自動取消並寫 `auto_cancel` 稽核；C 提示卡「撥打 165」→ 延後中；D「撥打 165」→ 已擋下；延後中「撥打 165」不改期限；答「沒有」→「仍要轉帳」→ 再確認 → 已送出；三種關懷電話結果都寫稽核，「確認是詐騙」後維持延後中
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/test_flow_delay.py -q`，通過
    - _Requirements: 9.7, 14.6, 15.9, 16.5, 16.7, 17.3, 17.4, 17.5, 17.6, 17.7, 17.8_

- [x] 11. 檢查點：A、B、C、D 主流程以 Mock 跑通
  - Ensure all tests pass, ask the user if questions arise.（確認 `pytest -q` 全部通過，有疑問先問團隊。）
  - 負責人：永恆（整體驗收），茂杰在 Demo 機操作
  - 手動驗證：在網頁依序跑 A、C、D 與 B（確認 → 回覆 → 延後 → 專員關懷電話 → 快轉 → 有 → 取消），每一步畫面與 context.md 第 4、17 節一致

- [ ] 12. 實作貼上訊息與 165 LINE ID 比對
  - [ ] 12.1 （人工任務）下載真實 165 詐騙 LINE ID 名單
    - 從 data.gov.tw 下載 165 詐騙 LINE ID 公開資料，存到 `data/raw/165_line_ids_real.csv`（已被 `.gitignore` 排除，絕不 commit，名單裡可能有被誤報的一般人）
    - 記下下載網址、更新日期與 CSV 欄位名稱，交給茂杰寫進 README（任務 17.1），並交給佑軍確認假名單欄位一致（任務 12.2）
    - 負責人：佑堂（不寫程式；換人未通過時改派給永恆）
    - 手動驗證：執行 `git status` 看不到這個檔案；`git check-ignore -v data/raw/165_line_ids_real.csv` 印出 `.gitignore` 規則；用文字編輯器打開，第一行是欄位名稱
    - _Requirements: 22.6_

  - [x] 12.2 建立 Demo 用 165 假名單與 `app/line_id.py` 的 `LineIdMatcher`
    - `data/165_line_ids.csv`：與真實名單相同欄位（任務 12.1 回報前先用 design.md 的 `line_id,reported_date,category`），只放明顯是假的 ID，包含「老師」訊息的 `fake_mentor_888`
    - `extract_line_ids(text)`、`match_165(ids)`（本機比對，去掉前綴 `@`／`＠`；CSV 讀取失敗視為無命中並印警告）、`strip_sensitive(text)`（LINE ID、電話、網址、10–16 位數字帳號都換成「[已移除]」），格式依 design.md「LineIdMatcher」
    - LINE ID 與名單內容不送到任何網路服務
    - 負責人：佑軍（負責人待確認）
    - 手動驗證：REPL 對「有問題加我 LINE：fake_mentor_888，電話 0900-000-000，網址 https://example.invalid」呼叫三個函式：抽出 `fake_mentor_888`、比對命中、移除後的文字不含 ID、電話與網址
    - _Requirements: 13.1, 13.2, 13.3, 13.9, 22.5, 22.12_

  - [x]* 12.3 撰寫 Property 12 的 property-based 測試
    - **Property 12: 抽出每一個嵌入的 LINE ID**
    - **Validates: Requirements 13.1, 13.9**
    - 檔案：`tests/properties/test_p12_extract_line_ids.py`；在任意中文文字中嵌入 0 到多個符合格式的 LINE ID（含 `@` 前綴與「LINE：」語境），每一個都被抽出
    - 負責人：佑軍（負責人待確認）
    - 手動驗證：執行 `pytest tests/properties/test_p12_extract_line_ids.py -q`，通過

  - [x] 12.4 實作 `ConversationEngine.paste()`
    - 流程：本機抽出並比對 LINE ID → `strip_sensitive` → 送給 LLM 的內容只有移除後的文字，命中時再加上「使用者貼上的訊息中有 LINE ID 命中 165 名單」這個事實 → 呼叫 LLM 用戶端一次 → 解析、正規化、截斷；失敗時走備援
    - 命中時，下一則回覆一定告知「你貼的 LINE ID 已被 165 通報過」：LLM 回覆已含這句就直接顯示；沒有就顯示這句加上 LLM 回覆的前 2 句（總共不超過 3 句）；備援回覆也加上這句（見 Notes 待確認 1）
    - 貼上不計入對話輪次；每場最多接受 3 則，第 4 則起拒絕且不呼叫 LLM；滿 4 輪後也不再接受
    - 回傳命中的 ID 清單給後台紅旗與稽核（稽核只記命中的 ID，不存貼上原文）；命中不改變風險等級
    - 負責人：佑軍（負責人待確認）
    - 手動驗證：REPL 用 B 的對話引擎與會記錄請求的 Mock，呼叫 `paste("王姐您好，保證金今晚前匯入才能出金，有問題加我 LINE：fake_mentor_888")`：回覆含「你貼的 LINE ID 已被 165 通報過」；印出 Mock 收到的請求，找不到 `fake_mentor_888`；輪次仍為 0；再貼 2 次（共 3 次）後第 4 次被拒絕，Mock 呼叫次數沒有增加
    - _Requirements: 2.8, 13.3, 13.4, 13.5, 13.7, 13.8, 13.10, 13.11, 13.12, 13.13, 13.14, 13.15, 13.17, 13.20, 21.8_

  - [x]* 12.5 撰寫 Property 13 的 property-based 測試
    - **Property 13: 送往 Bedrock 不含任何敏感片段**
    - **Validates: Requirements 13.3, 13.10, 21.8**
    - 檔案：`tests/properties/test_p13_no_sensitive_outbound.py`；在貼上訊息中任意嵌入 LINE ID、電話、網址、銀行帳號，Mock 收到的請求內容都不含其中任何一段
    - 負責人：佑軍（負責人待確認）
    - 手動驗證：執行 `pytest tests/properties/test_p13_no_sensitive_outbound.py -q`，通過

  - [x]* 12.6 撰寫 Property 14 的 property-based 測試
    - **Property 14: 對話輪次等於已回應的使用者回覆數**
    - **Validates: Requirements 11.2, 13.12, 13.13**
    - 檔案：`tests/properties/test_p14_turn_count.py`；任意交錯的使用者回覆與貼上訊息序列，輪次等於已回應的使用者回覆數，且不超過 4
    - 負責人：佑軍（負責人待確認）
    - 手動驗證：執行 `pytest tests/properties/test_p14_turn_count.py -q`，通過

  - [x]* 12.7 撰寫 Property 15 的 property-based 測試
    - **Property 15: 貼上觸發的 LLM 呼叫不超過 3 次**
    - **Validates: Requirements 13.15, 13.20**
    - 檔案：`tests/properties/test_p15_paste_call_cap.py`；任意交錯序列（含超過 3 則貼上），Mock 收到標記為貼上觸發的請求不超過 3 次
    - 負責人：佑軍（負責人待確認）
    - 手動驗證：執行 `pytest tests/properties/test_p15_paste_call_cap.py -q`，通過

  - [x] 12.8 新增貼上訊息的 API
    - `POST /api/conversation/paste` 呼叫 `paste()`；稽核寫入「165 命中」事件（只含命中的 ID）；被拒絕時回傳「已達貼上次數上限」
    - `GET /api/state` 加上 165 命中紅旗清單、貼上次數、貼上入口是否停用
    - 負責人：茂杰
    - 手動驗證：`/docs` 跑到 B 的對話後呼叫 `conversation/paste` 帶「老師」訊息，回應含「你貼的 LINE ID 已被 165 通報過」；`GET /api/state` 有一條 165 紅旗；打開 `logs/audit.jsonl` 最後幾行，只看得到 `fake_mentor_888`，看不到貼上的原文
    - _Requirements: 2.8, 2.9, 13.6, 13.8, 13.16, 13.17_

  - [x] 12.9 實作貼上入口、「老師」建議回覆與後台紅旗畫面
    - 一分鐘對話加入「貼上對方傳的訊息」入口（輸入框與送出）；貼上 3 次後停用並顯示「已達貼上次數上限」，對話框（未滿 4 輪時）、三個大按鈕與小連結仍可用；滿 4 輪後一併停用
    - Demo 控制列加入「老師」訊息的建議回覆按鈕（台詞見 Notes 待確認 3），點了只填入貼上輸入框，按送出才送
    - 後台面板以紅色顯示 165 命中紅旗
    - 負責人：茂杰
    - 手動驗證：按「情境 B」→ 確認 → 按「老師」建議回覆按鈕，文字出現在貼上輸入框而不是對話框；按送出，AI 下一則回覆提到「你貼的 LINE ID 已被 165 通報過」，後台出現紅旗，輪次沒有增加；連續貼 3 次後入口變灰並顯示「已達貼上次數上限」，對話框仍可送出
    - _Requirements: 2.8, 2.9, 6.6, 6.11, 6.13, 10.6, 13.5, 13.6, 13.16, 13.18, 13.19_

  - [x] 12.10 在 B 的完整流程測試補上貼上步驟
    - 修改 `tests/test_flow_b_full.py`：第一輪回覆後貼上「老師」訊息，斷言回覆含「你貼的 LINE ID 已被 165 通報過」、狀態有 165 紅旗、輪次不變、等級仍為 HIGH、Mock 收到的請求不含 `fake_mentor_888`、稽核有 165 命中事件且只含命中的 ID；逾時參數化案例中的備援回覆也含這句
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/test_flow_b_full.py -v`，兩個案例都通過
    - _Requirements: 2.8, 2.9, 2.16, 13.5, 13.6, 13.7, 13.8, 13.10_

- [x] 13. 完成銀行後台面板
  - [x] 13.1 補齊 `GET /api/state` 的後台資料
    - 整理成固定結構：風險結果（分數、等級、命中規則代碼與中文名稱、理由）、每輪分析（詐騙類型、階段、猜測的下一步或「無」、紅旗、信心值、是否備援）、165 命中紅旗、使用者最後決定與轉帳狀態、延後中清單、關懷電話紀錄、模型第二意見欄位（先為 `null`，任務 14.5 接上）
    - 負責人：茂杰
    - 手動驗證：跑完 B 的延後流程後打開 `http://127.0.0.1:8000/api/state`，上述欄位都在，內容與手機畫面一致
    - _Requirements: 12.6, 18.2, 18.3, 18.4, 18.7, 18.8_

  - [x] 13.2 完成後台面板畫面
    - 依任務 13.1 的結構分區顯示：評分（分數、等級色塊、命中規則、理由）、對話分析（每輪一列，含「備援回覆」標籤）、165 紅旗、最後決定與狀態、延後中清單與關懷電話、模型第二意見區塊（先顯示「模型第二意見無法提供」）；全部繁體中文；每 1 秒輪詢，事件後 2 秒內更新
    - 負責人：茂杰
    - 手動驗證：依序跑 A、C、D、B，每按一個按鈕後台都在 2 秒內更新；B 跑完時後台同時看得到 100 分／HIGH、7 條理由、假投資、猜測的下一步、165 紅旗、延後中清單與最後決定「取消」
    - _Requirements: 18.1, 18.2, 18.3, 18.4, 18.6, 18.7, 18.8, 24.2_

  - [x]* 13.3 撰寫後台狀態 API 的測試
    - 檔案：`tests/test_state_api.py`；每個改變狀態的 API 呼叫後，下一次 `GET /api/state` 立即反映；沒有猜測時顯示「無」；備援輪次標記為備援
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/test_state_api.py -q`，通過
    - _Requirements: 18.2, 18.3, 18.4, 18.6, 18.8_

- [x] 14. 實作 LightGBM 模型第二意見
  - [x] 14.1 撰寫 PaySim 離線訓練腳本 `scripts/train_second_opinion.py`
    - 從 Kaggle 手動下載 PaySim 原始檔到 `data/raw/`（不進 git、不上傳 AWS）
    - 只用 PaySim 具備、Demo 也能對應的特徵：交易類型、金額、來源帳戶轉帳前後餘額、`step` 換算的小時；收款方餘額欄位依 design.md 在訓練與推論都以缺值填入，兩邊特徵清單完全一致
    - 固定亂數種子，訓練後輸出 `models/second_opinion.txt`（不進 git），並印出驗證集 AUC 供參考
    - 負責人：佑軍（負責人待確認）
    - 手動驗證：執行 `python scripts/train_second_opinion.py --input data/raw/<PaySim 檔名>.csv`，完成後出現 `models/second_opinion.txt`；`git status` 看不到 PaySim 原始檔與模型檔
    - _Requirements: 19.1, 19.5, 19.6_

  - [x] 14.2 實作 `app/second_opinion.py` 的 `SecondOpinionModel`
    - `available()`：模型檔存在且可載入；`predict(transfer, balance, sim_time)`：轉成 PaySim 特徵（類型 `TRANSFER`、金額、轉帳前後餘額、模擬時間的小時）→ 機率乘 100 取整數 → 依 LOW 0–29、MEDIUM 30–59、HIGH 60 以上換算等級 → 以 `pred_contrib=True` 取絕對值最大的 3 個特徵
    - `needs_manual_review(risk_level, model_level)`：只在 HIGH 對 LOW 或 LOW 對 HIGH 時為真；風險等級為 BLOCK 時一律為假
    - 模型檔不存在或推論丟例外時回傳 `None`，不影響轉帳流程；PaySim 資料與模型只在本機使用，不送進 Bedrock
    - 負責人：佑軍（負責人待確認）
    - 手動驗證：有模型檔時，REPL 對 B 的轉帳呼叫 `predict`，得到 0–100 分、等級與 3 個特徵；把 `models/second_opinion.txt` 暫時改名後再呼叫，得到 `None` 且沒有例外
    - _Requirements: 19.1, 19.2, 19.3, 19.4, 19.5, 19.7, 19.8, 19.9, 19.10, 21.8_

  - [x]* 14.3 撰寫 Property 18 的 property-based 測試
    - **Property 18: 建議人工複查僅在相差兩級時出現**
    - **Validates: Requirements 19.3, 19.9, 19.10**
    - 檔案：`tests/properties/test_p18_manual_review.py`；任意風險等級（含 BLOCK）與任意 0–100 模型分數，`needs_manual_review` 只在 HIGH 對 LOW 或 LOW 對 HIGH 時為真
    - 負責人：佑軍（負責人待確認）
    - 手動驗證：執行 `pytest tests/properties/test_p18_manual_review.py -q`，通過

  - [x]* 14.4 撰寫模型第二意見的單元測試
    - 檔案：`tests/test_second_opinion.py`；模型檔不存在時回傳 `None`；相同、相差一級、相差兩級三組對照；只使用 PaySim 特徵（不含通話中、新收款人等）
    - 負責人：佑軍（負責人待確認）
    - 手動驗證：執行 `pytest tests/test_second_opinion.py -q`，通過（沒有模型檔的環境也能通過，因為測試用小型假模型或缺檔情境）
    - _Requirements: 19.3, 19.4, 19.5, 19.8_

  - [x] 14.5 把模型第二意見接進評分流程與後台面板
    - `POST /api/transfer/confirm` 評分後呼叫 `SecondOpinionModel`，結果放進 `GET /api/state`；風險等級與後續流程完全不看模型結果
    - 後台面板顯示模型分數、等級、前 3 個特徵，需要時顯示「建議人工複查」；模型無法使用時顯示「模型第二意見無法提供」
    - 負責人：茂杰
    - 手動驗證：有模型檔時跑 A–D，後台每筆都有模型分數與 3 個特徵，手機畫面與等級和沒有模型時完全相同；把模型檔改名後重啟，後台顯示「模型第二意見無法提供」，四筆情境照常跑完
    - _Requirements: 18.5, 19.1, 19.2, 19.3, 19.4, 19.8, 19.9_

- [x] 15. 補齊稽核紀錄
  - [x] 15.1 補齊所有稽核事件的欄位
    - 每筆轉帳評估事件包含：模擬時間、交易內容（帳號代碼、金額、用途，不含真實個資）、分數、等級、理由、是否進入對話、對話輪數、LLM 判斷結果、是否備援、使用者最後選擇
    - 延後流程每一步各寫一筆：延後、專員關懷電話與結果、快轉後的回答、送出或取消、48 小時自動取消（`event_type=auto_cancel`）；另含提示卡選擇、擋下（理由含「收款帳號命中警示帳戶名單」）、165 命中（只含命中的 ID）
    - 逐一檢查 `app/main.py`、`app/delay.py`、`app/conversation.py` 中每個改變狀態的地方都有寫稽核
    - 負責人：茂杰
    - 手動驗證：刪掉 `logs/audit.jsonl`，依序跑 A、C（仍要轉帳）、D、B 完整流程，打開檔案逐行檢查事件種類與欄位符合上述清單，且沒有貼上的原文
    - _Requirements: 1.4, 2.16, 3.8, 4.5, 8.3, 9.5, 12.7, 13.8, 15.7, 16.5, 17.7, 17.8, 20.1, 20.2, 20.3_

  - [x] 15.2 撰寫四筆情境的稽核序列測試
    - 檔案：`tests/test_audit_sequences.py`；A、B、C、D 各跑一次完整流程，斷言事件種類順序與必要欄位；B 的序列為評分、進入對話、對話輪次、165 命中、延後、快轉後的回答、取消；A、C、D 全程 Mock 呼叫次數為 0；稽核檔每行都能單獨解析
    - 這是稽核紀錄的驗收基準，不標為選做
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/test_audit_sequences.py -v`，4 個情境都通過
    - _Requirements: 1.4, 2.16, 3.8, 4.5, 14.4, 20.2, 20.3, 20.6_

- [ ] 16. 換上正式詐騙劇本庫
  - [ ] 16.1 （人工任務）準備正式詐騙劇本庫內容
    - 從 165 宣導文章與縣市案例整理，至少要有「假投資」（情境 B 會用到）
    - 送進 AWS（給 Fable 5.2 整理）前依 context.md 第 7 節清理：刪掉人名、電話、帳號、LINE ID、網址，具體金額改成模糊描述；`source_url` 在 Fable 整理完後再補上
    - 人工審核 Fable 的結果：`scam_type` 只用詐騙類型清單的六個名稱、`evidence` 是原文引用句、`guard_questions` 是反教戰提問且沒有指責語氣；交付符合 context.md 第 11 節格式的 JSON 檔給佑軍
    - 負責人：佑堂（不寫程式；換人未通過時改派給永恆）
    - 手動驗證：用文字編輯器搜尋檔案，除了 `source_url` 以外沒有網址，也沒有電話、帳號、LINE ID 或人名；每筆都有 `guard_questions`
    - _Requirements: 11.4, 22.7_

  - [ ] 16.2 換上正式劇本庫並驗證
    - 用佑堂交付的檔案取代 `data/scam_playbook.json` 的占位資料，以 `PlaybookLoader` 驗證，有錯就請佑堂修正內容
    - 若正式劇本的階段或預測說法與 `MockBedrockClient.demo_script_b()` 不一致，同步調整 `app/llm_client.py` 的 Mock 腳本
    - 負責人：佑軍
    - 手動驗證：執行 `python -c "from app.playbook import PlaybookLoader; print(len(PlaybookLoader().load('data/scam_playbook.json')))"` 印出筆數；`pytest -q` 全部通過；網頁以 `LLM_BACKEND=bedrock`、不設模型 ID 跑一次 B，備援問題來自正式劇本的 `guard_questions`
    - _Requirements: 11.4, 22.8, 22.9_

- [x] 17. README 與介面收尾
  - [x] 17.1 撰寫 `README.md`
    - 執行方式：建立 venv、`pip install -r requirements.txt`、複製 `.env.example` 為 `.env`、`uvicorn app.main:app`；說明 `LLM_BACKEND` 與 `BEDROCK_MODEL_ID`；測試一律用 Mock
    - 資料出處：PaySim（Kaggle，CC BY-SA 4.0）與下載方式；165 LINE ID 名單的下載網址與存放位置（`data/raw/`，不進 git）；帳戶與警示帳戶皆為合成資料；不使用任何真實銀行品牌
    - 負責人：茂杰（165 下載資訊由佑堂提供）
    - 手動驗證：在新資料夾 `git clone` 本 repo，只照 README 操作，能啟動網頁並跑完情境 A；README 找得到「CC BY-SA 4.0」與 165 名單下載網址
    - _Requirements: 19.6, 22.6, 23.2_

  - [x] 17.2 介面收尾
    - 手機外框外觀、三個大按鈕加大並固定在底部、「我已確認，仍要轉帳」為小字連結、等級色塊、「輸入中」動畫、「示範銀行」名稱；逐一檢查所有畫面文字為繁體中文、沒有任何真實銀行名稱或 logo
    - 只調整外觀，不新增功能
    - 負責人：茂杰
    - 手動驗證：在 Demo 機的投影解析度下跑完 A–D，三個大按鈕從對話一開始就明顯可見；在頁面按 Ctrl+F 搜尋「華南」等真實銀行名稱，找不到
    - _Requirements: 6.1, 10.4, 10.5, 24.1, 24.2, 24.3, 24.4_

  - [x]* 17.3 撰寫介面品牌與文字檢查測試
    - 檔案：`tests/test_ui_text.py`；掃描 `static/` 與 `app/` 的字串，不含禁用的真實銀行名稱清單，且含「示範銀行」
    - 負責人：茂杰
    - 手動驗證：執行 `pytest tests/test_ui_text.py -q`，通過
    - _Requirements: 24.4_

  - [x]* 17.4 撰寫評分效能冒煙測試
    - 檔案：`tests/test_perf_smoke.py`；四筆情境各評分一次，每次都在 1 秒內完成
    - 負責人：佑軍
    - 手動驗證：執行 `pytest tests/test_perf_smoke.py -q`，通過
    - _Requirements: 7.9_

- [ ] 18. 最終檢查點：以 Mock 用戶端從頭到尾跑完 A、B、C、D
  - Ensure all tests pass, ask the user if questions arise.（確認 `pytest -q` 全部通過，有疑問先問團隊。）
  - 負責人：永恆（整體驗收），茂杰在 Demo 機操作
  - 手動驗證：（1）`pytest -q` 全部通過，且 `tests/test_flow_acd.py`、`tests/test_flow_b_full.py`、`tests/test_audit_sequences.py` 都有執行；（2）`python scripts/check_secrets.py` 顯示「未發現金鑰」，`git status` 看不到 `.env`、`logs/`、`data/raw/`、`models/`；（3）不設 `LLM_BACKEND` 啟動 uvicorn，在網頁依序跑 A、C、D 與完整的 B（回覆、貼上「老師」訊息、延後、專員關懷電話、快轉、答「有」、取消），每一步的手機畫面、後台面板與 `logs/audit.jsonl` 都符合 context.md 第 4、12、13、17 節

- [ ] 19. （人工任務）真實 Bedrock 手動 Demo 彩排
  - 永恆登入 AWS，在 CloudShell（us-west-2）用 `aws bedrock list-inference-profiles --region us-west-2` 查出 Sonnet 5.5 的完整模型 ID，回報團隊並記到 context.md 第 18 節；查不到或太慢時用已驗證的 `us.anthropic.claude-haiku-5-5`
  - 茂杰在 Demo 機的 `.env` 設定 `LLM_BACKEND=bedrock`、`BEDROCK_MODEL_ID` 與金鑰（只放環境變數）；任何 commit 前先執行 `python scripts/check_secrets.py`
  - 跑 A、C、D（確認終端機沒有任何 Bedrock 請求），再跑完整的 B：最多 4 輪回覆加 1 次貼上，每輪都看得到「輸入中」，手機出現猜測的下一步與「你貼的 LINE ID 已被 165 通報過」，後台出現假投資、階段與猜測
  - 依 context.md 第 10 節重新測試換成 Sonnet 後的 system prompt：每則回覆不超過 3 句、只問 1 個問題、沒有「你被騙了」等指責；不符合時交給佑軍調整 prompt，再以 Mock 跑 `pytest -q` 確認沒有破壞測試
  - 備援演練：關掉 Wi-Fi（或拿掉 `BEDROCK_MODEL_ID` 後重啟）送一則回覆，手機照常顯示備援問題與三個大按鈕，後台顯示「備援回覆」，B 的延後、快轉、取消照常完成
  - 控制用量：每次彩排的 Bedrock 請求不超過 6 次，不寫任何迴圈腳本；全部在 12/4 17:30 繳交前（錄 Demo 影片前）完成，AWS 環境 21:00 關閉，不把任何東西只存在 AWS 上
  - 負責人：永恆（AWS 登入、模型 ID、驗收），茂杰（Demo 機操作），佑軍待命處理 Bedrock 與 prompt 問題
  - 手動驗證：彩排結束時，B 以真實 Bedrock 跑完一次且畫面與 Mock 版流程一致；備援演練成功；終端機紀錄中相鄰兩次 Bedrock 請求間隔都不小於 1.2 秒
  - _Requirements: 21.1, 21.2, 21.3, 21.6, 21.7, 23.1, 23.5, 23.6, 12.2, 12.5_

- [x] 20. 使用者主動轉接真人專員（context.md 第 17 節第 6 點）
  - [x] 20.1 延後管理器與 API
    - `app/delay.py`：`DelayManager.request_handoff(transfer, reasons, scam_type, guessed_next_step, stage)`：尚未決定 → `delay(source="轉接真人專員")`（確認時間 +24 小時、自動取消時間 +48 小時）；已是延後中 → 維持原本期限；已擋下／已送出／已取消 → `DelayError`。記下要求當下的詐騙類型、階段、猜測的下一步，寫一筆 `handoff_request` 稽核（需求 20.2 欄位由 API 層的 context 補上）
    - `DelayRecord` 新增 `handoff_requested` 等欄位；`to_payload()` 多 `handoff_requested`、`handoff_label`（「使用者要求真人專員」）、`handoff`（詐騙類型、階段、猜測的下一步或「無」、是否還在等專員）
    - `app/main.py`：decision action「轉接真人專員」與 `POST /api/conversation/handoff`（行為相同）；只在一分鐘對話中（或已是延後中）接受，其他情況 409；新畫面代碼 `handoff`，專員還沒來電前延後中的畫面都是轉接畫面，撥打關懷電話後換成來電驗證畫面，記錄結果後回到延後中畫面
    - 負責人：茂杰
    - 手動驗證：`pytest tests/test_flow_handoff.py -q` 通過
    - _Requirements: 25.2, 25.4, 25.5, 25.7, 25.8, 25.9_

  - [x] 20.2 手機畫面與後台
    - 一分鐘對話標題列右側加「轉接真人專員」次要按鈕（不是三個大按鈕之一）
    - 轉接畫面：「正在為你轉接示範銀行反詐專員」「這筆轉帳已暫停，不會送出。」，按鈕「取消這筆轉帳」「撥打 165」
    - 後台延後中清單：該筆顯示「使用者要求真人專員」標示，附「AI 已整理給專員」的詐騙類型、階段、猜測的下一步；既有「撥打關懷電話」流程不變
    - 負責人：茂杰
    - 手動驗證：情境 B →「確認轉帳」→ 送出建議回覆 →「轉接真人專員」，手機出現轉接畫面，後台延後中清單有標示與 AI 判斷；後台按「撥打關懷電話」，手機換成來電驗證畫面；記錄結果後手機回到延後中畫面
    - _Requirements: 25.1, 25.3, 25.6, 25.7_

  - [x] 20.3 撰寫轉接真人專員的流程測試
    - 檔案：`tests/test_flow_handoff.py`；B → 確認 → 回覆 → 轉接 → 延後中（期限同延後 24 小時）、後台標示與 AI 判斷、關懷電話可用、從未送出；`handoff_request` 稽核欄位；已是延後中時期限不變；D（已擋下）、A（已送出）、C（中風險）與沒有轉帳時拒絕
    - 負責人：茂杰
    - 手動驗證：`pytest tests/test_flow_handoff.py -v` 全部通過
    - _Requirements: 25.2, 25.4, 25.5, 25.6, 25.7, 25.8, 25.9_

- [ ] 21. 介面改版、三個網址與分享密碼
  - [x] 21.1 介面改版（只改外觀與排版，不改流程）
    - `static/style.css` 改用 CSS 變數：主色深藍 #0B3B5C、強調色青綠 #12A39A、背景 #F3F5F8、白色圓角卡片（16px）；字型 "Noto Sans TC", "PingFang TC", "Microsoft JhengHei", system-ui；輸入框 48px、主要按鈕 52px；等級膠囊 LOW #1E9E5A、MEDIUM #E6A100、HIGH #D93B3B、BLOCK #8E1B1B
    - 手機：頂部列（示範銀行與模擬時間）、轉出帳戶卡、金額千分位、聊天氣泡（AI 在左含頭像、使用者在右）、三個大按鈕固定在底部、「我已確認，仍要轉帳」小字連結、「貼上對方傳的訊息」可展開
    - Demo 控制列：分組的情境按鈕、通話中開關、建議回覆、「老師」訊息、快轉 24 小時與一行提示
    - 後台：頂部列（分數、等級、轉帳狀態、最後決定），下方卡片：評分理由、一分鐘對話分析、165 紅旗、延後中清單與專員關懷、模型第二意見，每張卡片都有空狀態文字
    - 不使用外部 CDN、網路字型或框架；`app.js` 用到的 ID 都保留
    - 負責人：茂杰
    - 手動驗證：在 Demo 機的投影解析度下跑完 A–D，三個大按鈕從對話一開始就看得到；Ctrl+F 搜尋真實銀行名稱找不到
    - _Requirements: 6.1, 10.4, 10.5, 18.1, 24.1, 24.2, 24.3, 24.4, 24.5, 24.6_

  - [x] 21.2 三個網址
    - `app/main.py`：`GET /phone`、`GET /backoffice` 回傳 `static/index.html`（在 static mount 之前註冊）
    - `index.html` 開頭依網址（或 `?view=phone|backoffice|desktop`）設定版面：`/` 桌面 Demo（三區並排，窄螢幕改為上下排）；`/phone` 只有手機 App、全螢幕、沒有假外框，支援 safe-area，底部可收合的「Demo 控制」抽屜；`/backoffice` 只有後台，手機上也能看
    - 三個版面共用同一個 session 與每秒輪詢，大家看到同一個即時狀態
    - 負責人：茂杰
    - 手動驗證：開三個分頁 `/`、`/phone`、`/backoffice`，在 `/phone` 的抽屜按「情境 B」並確認轉帳，另外兩頁 2 秒內同步
    - _Requirements: 18.6_

  - [x] 21.3 撰寫三個網址的測試
    - 檔案：`tests/test_views_auth.py`；`/`、`/phone`、`/backoffice` 都回傳 200 HTML
    - 負責人：茂杰
    - 手動驗證：`pytest tests/test_views_auth.py -q` 通過

  - [x] 21.4 選用的分享密碼 `DEMO_PASSWORD`
    - 非空時所有路徑都要 HTTP Basic（使用者名稱不限，`secrets.compare_digest` 比對密碼）；未設定或空字串時不驗證；密碼不印出、不寫稽核
    - `.env.example` 加 `DEMO_PASSWORD=` 與說明；`tests/conftest.py` 預設清掉 `DEMO_PASSWORD`，讓測試不受開發機設定影響
    - 負責人：茂杰
    - 手動驗證：`.env` 設 `DEMO_PASSWORD` 後用 `scripts\run_mock_lan.ps1` 啟動，瀏覽器跳出密碼框；輸錯被拒、輸對可以開
    - _Requirements: 23.1, 23.3_

  - [x] 21.5 撰寫分享密碼的測試
    - 檔案：`tests/test_views_auth.py`；未設定 → 200；設定後沒帶密碼 → 401、正確密碼 → 200、錯誤密碼 → 401
    - 負責人：茂杰
    - 手動驗證：`pytest tests/test_views_auth.py -q` 通過

  - [x] 21.6 啟動腳本的 `-Lan` 選項
    - `scripts/run_bedrock.ps1` 加 `-Lan`（`--host 0.0.0.0`）並印出區網網址；新增 `scripts/run_mock_lan.ps1`（`LLM_BACKEND=mock`）；`-Lan` 且沒有 `DEMO_PASSWORD` 時印出警告；字串只用 ASCII（Windows PowerShell 5.1 以 ANSI 讀檔）
    - 負責人：茂杰
    - 手動驗證：`powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_mock_lan.ps1 -Lan` 印出 `http://<IP>:8000/phone` 與警告（沒設密碼時）

  - [x] 21.7 README 與 Demo 腳本
    - README 加「用手機開 Demo（同一個 Wi-Fi）」「三個網址」「DEMO_PASSWORD」；`docs/demo-script.md` 的 B 流程補上按鈕位置與「轉接真人專員」
    - 負責人：茂杰

  - [ ] 21.8 （人工任務）用真的手機在同一個 Wi-Fi 驗證
    - 筆電用 `-Lan` 啟動，手機開 `/phone`、隊友開 `/backoffice`；確認手機上三個大按鈕在底部、輸入框不被鍵盤蓋住、iPhone 瀏海與底部橫條不擋到內容；比賽現場 Wi-Fi 若擋裝置互連，改用手機熱點
    - 負責人：茂杰（Demo 機）、永恆（驗收）
    - 手動驗證：手機與後台同步顯示 B 的完整流程

## Notes

- 標 `*` 的子任務是選做的測試任務，可以為了先讓 Demo 跑通而略過；四筆情境的驗收測試（3.2、5.3、10.7、12.10、15.2）不標選做。
- 每個 property 測試檔開頭加註解 `# Feature: pre-transfer-fraud-gatekeeper, Property {編號}: {property 內容}`，Hypothesis 至少跑 100 次（`max_examples=100`）。
- 所有測試一律用 `MockBedrockClient` 或假的 `converse_fn`；`tests/conftest.py` 會讓任何建立真實 boto3 client 的測試失敗。只有任務 9.2 的選做步驟與任務 19 會呼叫真實 Bedrock。
- 任務 12.1、16.1、19 是人工任務，不是程式碼任務，依團隊要求列入，Kiro 不執行這些任務。佑堂的 12.1、16.1 沒有程式相依，可以現在就開始；在相依圖中的位置只表示最晚要完成的時間點。
- 佑堂換人還在等主辦同意；如果沒通過，12.1、16.1 改派給永恆，其他任務不受影響。簡報與影片不在本清單內（不是程式碼任務）。
- LightGBM（14.1–14.4）與 165 比對（12.2–12.7）暫派佑軍，標「負責人待確認」（context.md 第 18 節）。延後管理器與稽核紀錄器在 context.md 第 15 節沒有指定負責人，暫派茂杰（整合整條流程），可依負載調整。
- 每個需要啟動伺服器的手動驗證，請自己在終端機執行 `uvicorn app.main:app --port 8000`，不要交給 Kiro 在背景執行。

### 開始實作前請團隊確認（會影響使用者看到的畫面）

1. **165 命中時的回覆組成**（任務 12.4）：預設是 LLM 回覆已含「你貼的 LINE ID 已被 165 通報過」就直接顯示；沒有含就顯示這句加上 LLM 回覆的前 2 句，總共仍不超過 3 句。另一個做法是把這句做成獨立的紅色系統訊息，放在 AI 回覆前面。
2. **第 4 輪備援回覆的引導句**（任務 7.9）：預設在備援問題後加上「如果還不確定，可以先從下方選一個：取消、延後 24 小時，或撥打 165 問問看。」
3. **建議回覆與「老師」訊息的台詞**（任務 7.14、12.9）：預設為「是投資群組的老師說要先繳保證金才能出金。」「老師說這件事先不要跟家人講。」；「老師」訊息為「王姐您好，保證金今晚 12 點前匯入才能出金喔，有問題加我 LINE：fake_mentor_888」。
4. **載入情境時是否整個重設**（任務 5.1）：預設按任一情境按鈕會清掉目前轉帳、對話與延後中清單，讓每次 Demo 結果相同。
5. **中風險提示卡的標題**（任務 5.2）：預設一律顯示「收款帳戶異常」。Demo 中只有 C 是 MEDIUM，所以不影響四筆情境；如果希望只有命中收款帳戶相關規則時才用這個標題，請告知。

### 實作假設（不影響使用者看到的畫面）

- 用環境變數 `LLM_BACKEND` 切換用戶端，未設定時一律用 Mock，避免開發時誤打真實 Bedrock。
- design.md 的 API 表沒有提示卡專用端點，中風險提示卡的選擇沿用 `POST /api/conversation/decision`。
- 真實 165 名單放 `data/raw/165_line_ids_real.csv`，Demo 流程只比對 repo 內的假名單 `data/165_line_ids.csv`。
- `models/` 不進 git；Demo 機需要自己跑任務 14.1 的訓練腳本或複製模型檔，沒有模型時後台顯示「模型第二意見無法提供」，流程照常。

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "2.1", "2.2"] },
    { "id": 2, "tasks": ["1.3", "2.3", "2.4", "3.1", "4.1"] },
    { "id": 3, "tasks": ["3.2", "3.3", "3.4", "3.5", "3.6", "3.7", "3.8", "4.2", "4.3", "4.4", "5.1"] },
    { "id": 4, "tasks": ["5.2", "5.3"] },
    { "id": 5, "tasks": ["6"] },
    { "id": 6, "tasks": ["7.1", "7.4", "7.5"] },
    { "id": 7, "tasks": ["7.2", "7.3", "7.6", "7.7", "7.8", "7.9"] },
    { "id": 8, "tasks": ["7.10", "7.11", "7.12", "7.13"] },
    { "id": 9, "tasks": ["7.14", "7.15"] },
    { "id": 10, "tasks": ["8"] },
    { "id": 11, "tasks": ["9.1", "10.1"] },
    { "id": 12, "tasks": ["9.2", "9.3", "9.4", "9.5", "10.2"] },
    { "id": 13, "tasks": ["10.3"] },
    { "id": 14, "tasks": ["10.4", "10.5", "10.7", "10.8"] },
    { "id": 15, "tasks": ["10.6"] },
    { "id": 16, "tasks": ["11"] },
    { "id": 17, "tasks": ["12.1", "12.2", "14.1"] },
    { "id": 18, "tasks": ["12.3", "12.4", "14.2"] },
    { "id": 19, "tasks": ["12.5", "12.6", "12.7", "12.8", "14.3", "14.4"] },
    { "id": 20, "tasks": ["12.9", "12.10", "13.1"] },
    { "id": 21, "tasks": ["13.2", "13.3"] },
    { "id": 22, "tasks": ["14.5"] },
    { "id": 23, "tasks": ["15.1"] },
    { "id": 24, "tasks": ["15.2", "16.1"] },
    { "id": 25, "tasks": ["16.2"] },
    { "id": 26, "tasks": ["17.1", "17.2", "17.4"] },
    { "id": 27, "tasks": ["17.3"] },
    { "id": 28, "tasks": ["18"] },
    { "id": 29, "tasks": ["19"] },
    { "id": 30, "tasks": ["20.1", "21.1", "21.4"] },
    { "id": 31, "tasks": ["20.2", "20.3", "21.2", "21.5", "21.6"] },
    { "id": 32, "tasks": ["21.3", "21.7"] },
    { "id": 33, "tasks": ["21.8"] }
  ]
}
```
