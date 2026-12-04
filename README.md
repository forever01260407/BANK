# 轉帳前詐騙守門員（示範銀行 Demo）

在銀行行動 App 的轉帳流程裡加一個「轉帳前守門員」：使用者按下「確認轉帳」後、真正送出前，系統先依規則評分，再分流。

| 等級 | 使用者看到的 | Demo 情境 |
| --- | --- | --- |
| LOW | 直接成功，完全無感 | A：小陳每月轉房租給常用房東 |
| MEDIUM | 「收款帳戶異常」提示卡，列出具體理由，由使用者決定；不確定時可按「幫我確認一下」回答 3 個問題，依回答**用固定規則**重新評估（可能提高為 HIGH，也可能降為 LOW 直接放行） | C：網拍付款給今天已有 14 個不同的人匯入的帳戶 |
| HIGH | 暫停轉帳（先保留、不送出），進入「一分鐘對話」，AI 猜詐騙的下一步；底部固定「取消轉帳」「轉接真人專員」「延後 24 小時」「撥打 165」。轉接真人專員時轉帳跟延後 24 小時一樣進入延後中，專員從後台打關懷電話接手，只能記錄結果，不能替使用者送出 | B：王阿姨深夜轉 150,000 元繳「保證金」 |
| BLOCK | 收款帳號在警示帳戶名單上，直接擋下（依規定，沒有任何送出方式）。畫面先說錢還在、為什麼不能轉，再提醒對方接下來可能「改給你另一個帳戶」、付款前可以怎麼確認；可以通報這個收款人或撥打 165 | D：租屋「房東」要求先匯訂金 |

Demo 是一個網頁，同一頁並排「Demo 控制列」「手機外框」「銀行後台面板」。銀行名稱一律用「示範銀行」，不使用任何真實銀行的名稱或 logo。所有帳戶、轉帳與警示帳戶資料都是合成的。

## 環境需求

- Windows 10/11 + PowerShell（macOS／Linux 指令類推）
- Python 3.11 以上
- 不需要資料庫，不部署到雲端。唯一的對外連線是 Amazon Bedrock（us-west-2），而且只在 `LLM_BACKEND=bedrock`、情境 B 的一分鐘對話中、使用者送出訊息時才會發生。

## 安裝

在 repo 根目錄執行：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

如果 PowerShell 不允許執行 `Activate.ps1`，先執行 `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`（只影響這個視窗）。

## 設定（`.env` 與環境變數）

`.env` 已被 `.gitignore` 排除，repo 裡只有 `.env.example`。**金鑰只放在 Demo 機的 `.env` 或環境變數，絕不寫進程式或 commit。**

| 變數 | 說明 |
| --- | --- |
| `LLM_BACKEND` | `mock`（預設）：使用 `MockBedrockClient`，回覆是預先寫好的腳本，不連網路。`bedrock`：手動 Demo 時才用，呼叫真實 Bedrock。其他值一律當成 `mock`。 |
| `BEDROCK_MODEL_ID` | Bedrock 模型（推論設定檔）ID。待 CloudShell 確認，步驟見 [docs/cloudshell-model-id.md](docs/cloudshell-model-id.md)。沒設定時不送請求，對話自動改用備援回覆。 |
| `AWS_REGION` | 固定 `us-west-2`（比賽規定）。 |
| `AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY`、`AWS_SESSION_TOKEN` | 只在 `LLM_BACKEND=bedrock` 時需要，留空就不會送出請求。 |
| `SECOND_OPINION_MODEL_PATH` | （選用）模型第二意見的模型檔路徑，預設 `models/second_opinion.txt`。 |
| `AUDIT_PATH` | （選用）稽核檔路徑，預設 `logs/audit.jsonl`。 |
| `DEMO_PASSWORD` | （選用）分享用密碼，見下方「DEMO_PASSWORD」。留空＝不需要密碼。 |

注意：程式只讀環境變數，不會自己讀 `.env`。Mock 模式什麼都不用設定。要用 Bedrock 時，先在同一個 PowerShell 視窗把 `.env` 載入成環境變數（空白的值會略過）：

```powershell
Get-Content .env | Where-Object { $_ -match '^\s*[A-Za-z_][A-Za-z0-9_]*\s*=' } | ForEach-Object {
  $name, $value = $_ -split '=', 2
  if ($value.Trim()) { Set-Item -Path ("env:" + $name.Trim()) -Value $value.Trim() }
}
```

## 啟動

```powershell
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --port 8000
```

打開 <http://127.0.0.1:8000/>。終端機會印出目前的設定，例如：

- `LLM：Mock` 或 `LLM：Bedrock（us-west-2，模型 ID 已設定）`（不會印出金鑰）
- `165 名單：Demo 假名單 ...`
- `模型第二意見：模型未載入（找不到模型檔 ...）` 或 `模型第二意見：已載入（...）`

API 文件在 <http://127.0.0.1:8000/docs>。

也可以用啟動腳本（會自己讀 `.env`，金鑰與密碼不會印出）：

```powershell
# Mock（不連 Bedrock）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_mock_lan.ps1
# 真實 Bedrock
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_bedrock.ps1
```

## 三個網址：/、/phone、/backoffice

三個網址共用同一個伺服器 session，每秒輪詢同一份狀態，所以大家看到的是同一筆轉帳、同一個畫面。

| 網址 | 給誰看 | 內容 |
| --- | --- | --- |
| `/` | 投影、錄影片 | 桌面 Demo：中央是手機外框，按右上角「Demo 控制列」「銀行後台」展開兩側面板 |
| `/phone` | 拿在手上的手機 | 只有手機 App，全螢幕、沒有假外框；按頂部列的「Demo 控制」從底部拉起控制列，可以直接在手機上選情境、填建議回覆、快轉 24 小時 |
| `/backoffice` | 評審或隊友 | 只有銀行後台面板，手機上也能看 |

也可以在任何網址後面加 `?view=phone`、`?view=backoffice` 或 `?view=desktop` 切換版面。

## 用手機開 Demo（同一個 Wi-Fi）

1. 筆電和手機連同一個 Wi-Fi（現場 Wi-Fi 擋裝置互連時，改用手機熱點）。
2. 建議先在 `.env` 設定 `DEMO_PASSWORD`（見下一節）。
3. 用 `-Lan` 啟動，伺服器會改聽 `0.0.0.0`，並印出區網網址：

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_mock_lan.ps1 -Lan
   # 或真實 Bedrock：scripts\run_bedrock.ps1 -Lan
   ```

4. 手機開印出來的 `http://<筆電 IP>:8000/phone`，隊友開 `/backoffice`。
5. 手機連不上時：Windows 第一次會問防火牆，選「私人網路」允許 Python；或用 `ipconfig` 確認筆電的 IPv4 位址。

沒設 `DEMO_PASSWORD` 又用 `-Lan` 時，腳本會印出警告：同一個網路上的任何人都能打開 Demo。

## DEMO_PASSWORD

- 在 `.env`（或環境變數）設定 `DEMO_PASSWORD=你的密碼`，每個網址（包含 API）都要先輸入密碼，瀏覽器會跳出登入框。使用者名稱隨便填，只比對密碼。
- 留空或不設定：不需要密碼。本機開發與所有測試都是這個情況。
- 密碼只用 HTTP Basic 傳送，同一個 Wi-Fi 下可以擋住路人，但不是加密連線；不要用重要的密碼。程式不會印出或記錄密碼。

## 測試與檢查

```powershell
python -m pytest -q
```

所有測試一律使用 `MockBedrockClient`；`tests/conftest.py` 會讓任何建立真實 boto3 連線的測試直接失敗，所以跑測試不會消耗 Bedrock 額度。測試也不需要模型檔或 PaySim 資料。

一次跑完所有檢查（重新產生合成資料並確認沒有變化、金鑰檢查、`app/` 不讀真實時鐘、pytest），結果寫到 `logs/verify.txt`：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify.ps1
```

上傳 GitHub 前一定要執行一次金鑰檢查，看到「未發現金鑰」才 push：

```powershell
python scripts/check_secrets.py
```

## Demo 操作（A、B、C、D）

畫面一開始只有中央的手機；按右上角「Demo 控制列」「銀行後台」展開兩側面板（再按一次或按面板右上角 × 收起）。控制列收起時如果有建議回覆或「快轉 24 小時」可以用，按鈕會亮一個黃點。

完整的逐步操作與台詞見 [docs/demo-script.md](docs/demo-script.md)。簡要版（按情境按鈕後手機停在 App 首頁，先按首頁的「轉帳」才會看到已填好的表單）：

1. **情境 A**：按「情境 A」→「轉帳」→「確認轉帳」。手機直接顯示轉帳成功；後台 0 分、LOW。按「完成」回到首頁，餘額已扣掉這筆、最近交易多一筆。
2. **情境 C**：按「情境 C」→「轉帳」→「確認轉帳」。手機顯示「收款帳戶異常」與兩條理由；後台 35 分、MEDIUM。按「幫我確認一下」，依序點「對方叫我加 LINE 私下聊」→「有」→「有」（也可以自己打字），守門員重新評估為 35 → 90 分、高風險，按「取消轉帳」。改點「在拍賣平台上，訊息都在平台裡」→「沒有」→「沒有」會降為 10 分、低風險，「確認轉帳」直接送出。
3. **情境 D**：按「情境 D」→「轉帳」→「確認轉帳」。手機顯示「這筆轉帳已幫你擋下」、8,000 元還在帳戶裡、「這個帳戶已被通報為警示帳戶」與原因，沒有送出按鈕。往下是「對方接下來可能會說」（改匯另一個帳戶等）和付租屋訂金前的確認方式。在「通報這個收款人」點「LINE 或私訊」，後台收款端監控會標示這個帳戶被通報 1 次（不改分數）。按「撥打 165 問問看」出現模擬撥號畫面，「結束通話」回到擋下畫面。
4. **情境 B**：按「情境 B」（「模擬：通話中」自動打開）→「轉帳」→「確認轉帳」，進入一分鐘對話。開場分三則：先說明自己是守門員、這筆錢還沒轉出，再說明原因與「決定權在你」，最後問「現在有人在電話或 LINE 上指導你操作嗎？」，下方有快速回覆可以直接點。
   1. 按控制列的建議回覆「是投資群組的老師說要先繳保證金才能出金。」，文字只會填進對話框，按「送出」。AI 猜出下一步：還會用稅金、解凍費等名目要你匯款。
   2. 按控制列的「老師」訊息（「貼上對方傳的訊息」會自動展開），按「送出」。AI 回覆「你貼的 LINE ID 已被 165 通報過」，後台出現 165 紅旗。
   3. 按底部的「延後 24 小時」。延後中畫面保留剛才的猜測，後台「延後中清單」出現這筆（可在這裡示範「撥打關懷電話」）。
      - 另一條路：按底部的「轉接真人專員」。轉帳一樣進入延後中、不會送出，手機顯示「正在為你轉接示範銀行反詐專員」；後台延後中清單標示「使用者要求真人專員」並附 AI 整理的詐騙類型、階段與猜測的下一步，專員按「撥打關懷電話」接手，結束後記錄通話結果。
   4. 按控制列「快轉 24 小時」→ 回答「有」→ 手機顯示「這就是昨天猜到的下一步」→ 按「取消」，錢沒有轉出。

按任何情境按鈕都會清掉目前的轉帳、對話與延後中清單，每次 Demo 結果都一樣。所有時間都是模擬時間。

### 手機 App

手機外框是一個簡化的行動銀行 App：底部分頁「首頁／轉帳／通知／我的」，以及帳戶總覽、轉帳選單、約定帳戶與常用收款人、安全中心、轉帳前守門員說明、轉帳限額等多層選單（可按左上角返回）。帳戶、暱稱與交易都是合成資料；這次 Demo 中送出的轉帳會扣掉首頁餘額並列在最近交易，攔截、延後中、取消的不會。繳費、信用卡等沒有做的功能只會顯示「示範版尚未開放這項功能」。守門員流程（提示卡、確認問答、一分鐘對話、轉接真人專員、擋下、延後）進行中時，手機只顯示守門員畫面；結果畫面的「完成」「回首頁」回到 App。網址加上 `#page=guard`（或 `payees`、`accounts`、`notices`、`me` 等）可以直接打開某一頁。

### 銀行後台的三個分頁

- **本筆轉帳**（預設）：原本的評分（重新評估過會多一行「原本 35 分 MEDIUM → 90 分 HIGH」）、一分鐘對話分析、165 紅旗、最後決定、延後中清單（使用者要求真人專員的轉帳會標示出來，附 AI 整理的摘要與「撥打關懷電話」）、模型第二意見。評分區多了「收款端檢查」，顯示這筆收款帳戶的人頭帳戶分數。
- **營運 KPI**，由上而下四塊：
  1. **成效總覽**：守住的金額（大卡）、評估筆數、打擾率、警示後仍送出比例。
  2. **各等級處理結果**：風險等級分布長條，與每個等級最後送出、取消、擋下、待決定的筆數表。
  3. **守門機制成效**：幫我確認一下、一分鐘對話、轉接真人專員、延後 24 小時、警示帳戶擋下，各用了幾次與結果；沒用到的顯示為灰色。
  4. **轉帳紀錄**：每筆轉帳（最新在上）的使用者、金額、等級（重新評估過會顯示「中風險 → 高風險」）、一路經過的步驟與結果。
  
  最下面是收款端摘要（疑似人頭帳戶、觀察中、使用者通報）。數字是這次執行實際跑過的轉帳即時累計；**情境按鈕不會清掉 KPI**，按「重設統計」或重啟後端才會歸零。誤擋率需要使用者申訴或事後確認，這裡不計算。
- **收款端監控**：把守門員倒過來，從收款帳戶的金流找人頭帳戶，規則 M1–M7（開戶天數短、多人匯入、快進快出、匯入後幾乎全數轉出、金流與申報收入不符、匯款人多為首次往來、頻繁 ATM 提領），依分數排序並給處理建議。

收款端偵測和 KPI 都**只在後台顯示**：不改變轉帳的風險等級與手機畫面，也不會自動把帳戶列入警示名單（列為警示帳戶要由專員人工審查）。網址加上 `#kpi` 或 `#mule` 會展開後台並直接打開該分頁。

## 資料與出處

| 資料 | 來源 | 位置 | 進 git |
| --- | --- | --- | --- |
| 帳戶、轉帳歷史、收款帳戶資訊（含收款端金流：申報身分與月收入、24 小時匯入／轉出、平均停留分鐘、首次往來比例、ATM 提領次數） | `scripts/generate_data.py` 合成（固定數值，重跑結果不變）；除了 A–D 的四個收款帳戶，另有 3 個只出現在後台的對照帳戶 | `data/accounts.json`、`data/transactions.json` | 是 |
| 警示帳戶名單 | 自製假名單 | `data/watchlist.json` | 是 |
| 165 詐騙 LINE ID（Demo 用） | 自製、明顯是假的 ID，格式與真實名單相同 | `data/165_line_ids.csv` | 是 |
| 165 詐騙 LINE ID（真實） | 政府資料開放平臺 data.gov.tw 的 165 詐騙 LINE ID 公開資料。下載網址、更新日期與欄位名稱：**待佑堂提供（任務 12.1）** | `data/raw/165_line_ids_real.csv` | **否** |
| 詐騙劇本庫 | 依 165 宣導文章與案例整理。目前是團隊依公開宣導常識自寫的草稿，`evidence` 與 `source_url` 待佑堂補上（任務 16.1，檢查清單見 [docs/playbook-review-checklist.md](docs/playbook-review-checklist.md)） | `data/scam_playbook.json` | 是 |
| 模型第二意見的訓練資料 | PaySim（見下方） | `data/raw/` | **否** |
| 訓練好的模型 | `scripts/train_second_opinion.py` 產生 | `models/second_opinion.txt` | **否** |
| 稽核紀錄 | 執行時產生 | `logs/audit.jsonl` | **否** |

### 165 名單

- 真實名單只在筆電上比對，不送進 Bedrock，也不放進 GitHub（名單裡可能有被誤報的一般人）。
- 把下載的 CSV 存成 `data/raw/165_line_ids_real.csv`，重啟後端就會和 Demo 假名單合併比對。第一行必須是欄位名稱；程式優先找名稱為 `line_id` 的欄位，其次是名稱含「line」「帳號」「id」的欄位。
- 使用者貼上的訊息只在本機抽出 LINE ID 比對；送給 Bedrock 前會把 LINE ID、電話、網址、帳號都換成「[已移除]」，命中時只告訴 LLM「有命中」這個事實。稽核只記命中的 ID，不保存貼上的原文。

### PaySim（模型第二意見）

- 資料集：PaySim，Kaggle「Synthetic Financial Datasets For Fraud Detection」（作者 Edgar Lopez-Rojas），授權 **CC BY-SA 4.0**。相關論文：E. A. Lopez-Rojas, A. Elmir, S. Axelsson, "PaySim: A financial mobile money simulator for fraud detection", EMSS 2016。
- 本 repo 不包含 PaySim 原始檔，也不包含訓練好的模型。原始檔只在筆電上使用，不上傳 AWS。
- 訓練方式：從 Kaggle 手動下載 CSV 放到 `data/raw/`，再執行

  ```powershell
  python scripts/train_second_opinion.py --input data/raw/<PaySim 檔名>.csv
  ```

  腳本使用固定亂數種子，輸出 `models/second_opinion.txt` 並印出驗證集 AUC。找不到資料檔時會印出下載說明並以非 0 結束碼離開。
- 模型只用 PaySim 具備的特徵：交易類型（Demo 一律對應 `TRANSFER`）、金額、轉帳前後餘額、一天中的小時；收款方餘額欄位在 Demo 沒有對應資料，訓練與推論都填缺值。PaySim 的金額單位與新臺幣不同，分數只供後台參考。
- 後台顯示模型分數（0–100）、等級（與規則相同門檻）、貢獻最大的 3 個特徵；只有規則與模型差兩級（HIGH 對 LOW）時才顯示「建議人工複查」。**模型結果不改變風險等級，也不影響任何流程。** 沒有模型檔時後台顯示「模型第二意見無法提供」，四筆情境照常跑完。

## 程式結構

```
app/
  main.py            FastAPI 端點與整條流程；GET /api/state 的 back_office 是後台面板資料
  session.py         單一 Demo session（載入情境時整個重設）
  scenarios.py       A、B、C、D 的預設（使用者、模擬時間、表單、通話開關）
  sim_clock.py       模擬時鐘；整個 app 只從這裡取「目前時間」
  data_store.py      讀取 data/*.json，組出評分用的事實
  risk_scorer.py     規則 R1–R10 加權評分、警示帳戶名單 BLOCK
  conversation.py    一分鐘對話：固定開場（三則）、快速回覆、每輪呼叫 LLM、正規化、截斷、備援、貼上訊息
  recheck.py         中風險「幫我確認一下」：依用途挑 3 題，用固定加減分重新評估（不交給 LLM）
  block_guide.py     擋下畫面的固定說明：為什麼不能轉、對方下一步、付款前的確認方式、通報管道
  llm_client.py      LLM 介面、report_analysis 工具定義、MockBedrockClient
  bedrock_client.py  Bedrock Converse 用戶端（1.2 秒節流、重試、20 秒上限、快取）
  line_id.py         165 LINE ID 抽出、本機比對、敏感片段移除
  playbook.py        詐騙劇本庫載入與驗證
  delay.py           延後 24 小時、24 小時後確認、48 小時自動取消、專員關懷電話
  second_opinion.py  LightGBM 模型第二意見
  mule_detector.py   收款端人頭帳戶偵測（規則 M1–M7，只供後台顯示）
  kpi.py             營運 KPI 計算（打擾率、守住的金額、警示後仍送出等）
  audit.py           稽核紀錄（JSON Lines，模擬時間）
static/              單頁 HTML + 原生 JavaScript（手機外框、Demo 控制列、銀行後台面板；依網址切換 /、/phone、/backoffice 版面）
scripts/             generate_data.py、check_secrets.py、train_second_opinion.py、verify.ps1、run_bedrock.ps1、run_mock_lan.ps1
tests/               pytest + Hypothesis；tests/properties/ 每條 Property 一個檔案
docs/                Demo 腳本、Pitch 草稿、CloudShell 步驟、劇本審核清單、早上檢查清單
```

## 安全與比賽規定

- AWS 金鑰只從環境變數讀取；`.env`、`logs/`、`data/raw/`、`models/` 都在 `.gitignore`。
- Bedrock 只用 us-west-2；相鄰兩次請求至少間隔 1.2 秒，失敗時指數退避，每則訊息最多 3 次請求、累計 20 秒就停止並改用備援回覆；相同請求直接用快取。沒有任何迴圈或背景排程呼叫 Bedrock。
- 測試與開發一律用 Mock；只有手動 Demo 時才呼叫真實 Bedrock。
- 不使用任何真實個人資料或真實銀行品牌。
