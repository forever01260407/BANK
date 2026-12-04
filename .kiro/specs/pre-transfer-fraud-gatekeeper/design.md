# Design Document

## Overview

本文件描述「轉帳前詐騙守門員」Demo 的技術設計，對應 `requirements.md` 的需求 1 至需求 24，並遵守 `.kiro/steering/context.md`（下稱 context.md）第 7、14 節的硬性限制與 `kickoff.md` 的要求。

守門員是一個嵌進銀行行動 App 轉帳流程的模組。使用者按下「確認轉帳」後、轉帳真正送出前，系統以加權規則評分，依等級分流（LOW 放行、MEDIUM 提示卡、HIGH 一分鐘對話、BLOCK 直接擋下）。Demo 以單一網頁呈現手機外框、Demo 控制列與銀行後台面板，後端為 FastAPI，資料存放於本機 JSON 檔，稽核以 JSON Lines 寫入 `logs/audit.jsonl`。唯一的對外網路呼叫是 Amazon Bedrock（us-west-2），且只在等級為 HIGH 的一分鐘對話中、由使用者送出訊息時觸發。

### 設計目標（依優先順序）

1. **四筆情境一定跑得通**：A=LOW、B=HIGH、C=MEDIUM、D=BLOCK 從頭到尾可重現（context.md 第 2 節）。
2. **可重現**：所有與使用者可見行為相關的判斷只依模擬時間，不讀電腦真實時鐘（需求 5）。
3. **安全守規**：金鑰只走環境變數、測試一律用 mock、不部署上雲、Bedrock 節流與快取（context.md 第 7 節）。
4. **判斷可被看見**：後台面板即時呈現評分、對話分析、延後清單與模型第二意見（需求 18）。

### 設計決策摘要

| 決策 | 選擇 | 理由 / 來源 |
| --- | --- | --- |
| 後端 | FastAPI（Python 3.11+） | context.md 第 8 節；輕量、方便前端呼叫 |
| 前端 | 單頁 HTML + 原生 JavaScript（無框架） | context.md 第 8 節；看起來像 App 又不用打包 |
| 風險評分 | 加權規則，規則直接產生中文理由 | context.md 第 8、9 節；結果可預測、不吃 Bedrock 額度 |
| LLM 輸出 | Converse API 的 tool use 強制結構化 JSON | context.md 第 8、10 節；比「請輸出 JSON」再解析可靠 |
| 第二意見 | 離線以 PaySim 訓練 LightGBM，只在後台顯示，不改變等級 | context.md 第 8 節、需求 19 |
| 資料 | 本機 JSON 檔 + 165 名單 CSV | context.md 第 8、11 節；不需資料庫 |
| 稽核 | 每事件一行 JSON（JSON Lines） | context.md 第 13 節；證明「已採取合理措施」 |
| 後台更新 | 前端每 1 秒輪詢 `GET /api/state` | 原生 JS 最簡單、可在 2 秒內更新（需求 18.6） |
| 狀態保存 | 後端記憶體內單一 Demo session + 本機 JSON 靜態資料 | Demo 單人操作，不需多租戶或資料庫 |

### 範圍外（context.md 第 14 節、需求範圍外）

不做真實 App、真實銀行系統、登入/會員、資料庫、雲端部署、Bedrock 知識庫、深度學習/GNN、E 情境，不使用任何真實個資或真實銀行品牌。本設計不新增需求文件以外的功能。

---

## Architecture

### 系統組成

整個 Demo 在筆電本機執行：瀏覽器載入單頁前端，前端以 HTTP 呼叫本機 FastAPI 後端；後端只在 HIGH 對話中呼叫 Bedrock（us-west-2）。

```mermaid
graph TB
  subgraph Browser["瀏覽器（單一網頁）"]
    Phone["手機外框 Phone_UI"]
    Ctrl["Demo 控制列 Demo_Control_Bar"]
    Panel["銀行後台面板 Back_Office_Panel"]
  end

  subgraph Backend["FastAPI 後端（本機）"]
    API["HTTP API 層 / SessionState"]
    Scorer["RiskScorer 風險評分器"]
    Conv["ConversationEngine 對話引擎"]
    LLM["LLMClient / MockBedrockClient"]
    Line["LineIdMatcher 165 比對器"]
    Delay["DelayManager 延後管理器"]
    Clock["SimClock 模擬時鐘"]
    Second["SecondOpinionModel LightGBM"]
    Audit["AuditLogger 稽核紀錄器"]
    Playbook["PlaybookLoader 劇本庫載入器"]
  end

  subgraph Files["本機檔案"]
    FJson["data/*.json"]
    F165["data/165_line_ids.csv"]
    FModel["models/second_opinion.txt"]
    FLog["logs/audit.jsonl"]
  end

  Bedrock["Amazon Bedrock（us-west-2）\nConverse API"]

  Phone -->|HTTP| API
  Ctrl -->|HTTP| API
  Panel -->|輪詢 HTTP| API
  API --> Scorer & Conv & Delay & Clock & Second & Audit
  Conv --> LLM
  Conv --> Line
  Conv --> Playbook
  Scorer --> FJson
  Line --> F165
  Second --> FModel
  Audit --> FLog
  Playbook --> FJson
  LLM -.->|僅手動 Demo，HIGH 對話| Bedrock
```

### 轉帳流程（分流）

```mermaid
flowchart TD
  Confirm["使用者按『確認轉帳』"] --> Score["RiskScorer 評分"]
  Score --> Watch{"命中警示帳戶名單?"}
  Watch -->|是| Block["BLOCK：擋下畫面 / 狀態=已擋下"]
  Watch -->|否| Lvl{"依分數門檻"}
  Lvl -->|"0–29 LOW"| Low["直接送出 / 成功畫面"]
  Lvl -->|"30–59 MEDIUM"| Med["中風險提示卡"]
  Lvl -->|"60–100 HIGH"| High["暫停轉帳 / 開啟一分鐘對話"]
  Med --> MedChoice{"使用者選擇"}
  MedChoice -->|取消轉帳| Cancel["狀態=已取消"]
  MedChoice -->|仍要轉帳| Sent["狀態=已送出 / 成功畫面"]
  MedChoice -->|撥打165| DelayNode["DelayManager：狀態=延後中"]
  High --> Conv["一分鐘對話（最多 4 輪）"]
  Conv --> Decision{"三個大按鈕 / 仍要轉帳"}
  Decision -->|取消| Cancel
  Decision -->|延後24小時| DelayNode
  Decision -->|撥打165| DelayNode
  Decision -->|我已確認仍要轉帳 → 再確認| Sent
```

每一個節點都會呼叫 `AuditLogger` 寫入稽核事件（需求 20），後台面板同時更新（需求 18）。

### 資料流（重點）

1. **載入情境**：Demo 控制列按鈕 → 後端設定 `SimClock`、目前使用者、表單內容、通話開關（需求 1.1、5.2、5.3、6.3）。
2. **評分**：`RiskScorer` 讀 `data/accounts.json`、`data/transactions.json`、`data/watchlist.json` 與目前模擬時間，產生 `RiskResult`（需求 7）。
3. **對話**：HIGH 時 `ConversationEngine` 以固定模板產生開場訊息（不呼叫 LLM），之後每則使用者回覆呼叫 `LLMClient` 一次，失敗則用 `PlaybookLoader` 的 `guard_questions` 走備援（需求 10、11、12）。
4. **貼上訊息**：`LineIdMatcher` 在本機抽出並比對 LINE ID，移除敏感片段後只把「命中事實」交給 LLM（需求 13）。
5. **延後/專員/快轉**：`DelayManager` 管理延後中轉帳的狀態、24 小時確認與 48 小時自動取消（需求 15、16、17）。
6. **第二意見**：`SecondOpinionModel` 以 PaySim 特徵計算分數與前 3 特徵，只顯示在後台（需求 19）。
7. **稽核**：每個事件經 `AuditLogger` 以一行 JSON 寫入（需求 20）。

### 技術限制對應（context.md 第 7 節）

- Bedrock 只用 us-west-2；模型由 `BEDROCK_MODEL_ID` 指定；每秒 < 1 請求（相鄰呼叫 ≥ 1.2 秒）、指數退避、快取（需求 21）。
- 165 名單與 PaySim 資料只在本機處理，不送進 Bedrock（需求 13、19、21.8）。
- 金鑰只走環境變數、`.env` 入 `.gitignore`、repo 只放 `.env.example`（需求 23）。
- 單元/開發測試一律用 `MockBedrockClient`，不呼叫真實 Bedrock（需求 23.4）。
- 全部在筆電執行，不部署上雲、不建立公開存取資源（需求 23.6）。

---

## Components and Interfaces

以下以 Python 型別註記描述介面。實作語言為 Python 3.11+；資料結構以 `dataclass` 或 Pydantic model 表示。

### SimClock（模擬時鐘，需求 5）

負責提供模擬「目前時間」。風險評分、延後期限、稽核時間都只向它取時間；Bedrock 的節流/逾時/重試不經過它，改用真實經過時間。

```python
class SimClock:
    def now(self) -> datetime: ...              # 回傳目前模擬時間
    def set(self, t: datetime) -> None: ...      # 載入情境時設定
    def advance(self, delta: timedelta) -> None: ...  # 快轉 24 小時
```

### RiskScorer（風險評分器，需求 7）

純函式式元件：輸入轉帳請求、帳戶資料、收款帳戶資訊、模擬時間，輸出 `RiskResult`。對相同輸入必定得到相同輸出（需求 7.11），且不讀真實時鐘。

```python
class RiskScorer:
    def score(self, ctx: ScoringContext) -> RiskResult: ...
```

- 先檢查警示帳戶名單；命中則直接回傳 `level=BLOCK`，不計分數門檻（需求 7.7、7.13）。
- 否則依「規則表」逐條判斷，命中就加權並產生一條中文理由（含具體事實），最後依各規則貢獻由高到低排序 `reasons`（需求 7.4、7.5）。
- `score` 夾在 0–100；超過 100 以 100 計（需求 7.10）。
- 依門檻換算等級（需求 7.8）。

### 規則表與權重（本設計提出）

分數門檻：

| 等級 | 分數區間 |
| --- | --- |
| LOW | 0–29 |
| MEDIUM | 30–59 |
| HIGH | 60–100 |
| BLOCK | 收款帳號命中警示帳戶名單（不走分數） |

加權規則（命中才計分，理由須帶具體事實）：

| 代碼 | 特徵 | 命中條件 | 權重 | 理由範本 |
| --- | --- | --- | --- | --- |
| R1 | 第一次轉給此收款人 | 轉帳歷史中沒有此收款帳號 | 15 | 「這是你第一次轉帳給這個收款人」 |
| R2 | 近期新增的約定帳戶 | 約定帳戶於 ≤ 7 天內新增 | 20 | 「這個收款帳戶是 {n} 天前才新增的約定帳戶」 |
| R3 | 金額是平常的多倍 | ratio = 金額 / 90 天中位數；≥10→25、≥5→15、≥3→8 | 8/15/25 | 「轉帳金額是你過去 90 天平常金額的 {ratio} 倍」 |
| R4 | 轉帳後餘額幾乎歸零 | 轉帳後餘額 ≤ 原餘額 × 10% | 20 | 「轉帳後帳戶餘額幾乎歸零（只剩 {rem} 元）」 |
| R5 | 深夜交易 | 模擬時間 23:00（含）–06:00（不含） | 10 | 「這是深夜 {hh:mm} 的轉帳」 |
| R6 | 短時間多個新約定帳戶 | 近 7 天新增約定帳戶 ≥ 3 個 | 10 | 「你近期短時間內新增了 {k} 個約定帳戶」 |
| R7 | 收款帳戶開戶天數短 | 收款帳戶開戶 ≤ 30 天 | 15 | 「收款帳戶開戶僅 {d} 天」 |
| R8 | 近 24 小時多人匯入 | 收款帳戶近 24 小時不同匯款人 ≥ 10 人 | 20 | 「這個收款帳戶近 24 小時有 {m} 個不同的人匯入」 |
| R9 | 用途關鍵字 | 用途含「投資/保證金/解凍/監管/稅金」 | 15 | 「用途欄出現『{kw}』」 |
| R10 | 通話中 | 模擬狀態「通話中」為開啟 | 15 | 「你目前可能正在通話中」 |

`R3` 以「單一特徵分級」處理，整體仍為各特徵權重相加；因此「其他條件相同下多命中一項特徵」必然使分數不低於原本（需求 7.12 單調性），且所有權重為正、取 `min(100, 總分)` 不破壞單調性。

### 四筆情境的背景數值與試算（本設計提出）

需求 1–4 未指定的背景數值由設計補齊。共用使用者資料：

- **小陳**（情境 A、C、D）：餘額 48,000 元、過去 90 天轉帳中位數 12,000 元。
- **王阿姨**（情境 B）：餘額 158,000 元、過去 90 天轉帳中位數 3,000 元（需求 2.2 指定）。

| 情境 | 關鍵背景數值 | 命中規則與分數 | 結果 |
| --- | --- | --- | --- |
| A | 1 號 10:00；收款=常用房東帳戶（開戶 420 天、非新增、歷史多次轉入）；金額 15,000（15000/12000=1.25 倍 < 3）；用途「房租」；通話關閉；轉後餘額 33,000 | 無任一規則命中 → 0 分 | **LOW** ✓ |
| B | 23:00；收款=3 天前新增約定帳戶、開戶 20 天；金額 150,000（/3000=50 倍）；轉後餘額 8,000（/158000≈5%）；用途「投資」；通話開啟 | R2(20)+R3(25)+R4(20)+R5(10)+R7(15)+R9(15)+R10(15)=120→上限 100 | **HIGH** ✓ |
| C | 14:30；收款=從未轉過、開戶 180 天、近 24 小時 14 人匯入；金額 3,000；用途「網拍（二手票）」；通話關閉 | R1(15)+R8(20)=35（< 60，不升 HIGH） | **MEDIUM** ✓ |
| D | 11:00；收款帳號在 `data/watchlist.json`；金額 8,000；用途「訂金」 | 命中警示帳戶名單（不走分數） | **BLOCK** ✓ |

B 的 `reasons` 依貢獻排序：R3(25) → R2/R4(20) → R7/R9/R10(15) → R5(10)，前段即包含需求 2.4 指定的「轉帳後餘額幾乎歸零」「金額是平常的 50 倍」「收款帳戶開戶僅 20 天」三條（其餘為額外理由，符合「包含」之意）。C 僅命中兩項、總分 35，確保不會升到 HIGH（需求 3.4）。D 不論其他特徵一律 BLOCK（需求 4.2、7.13）。

### LLMClient（LLM 用戶端，需求 21）與 MockBedrockClient（需求 23.4）

封裝 bedrock-runtime 的 Converse API，負責節流、重試、逾時、快取。所有時間計算以真實經過時間（`time.monotonic()`），與 `SimClock` 無關（需求 5.6、21.3）。

```python
class LLMClient(Protocol):
    def analyze(self, request: LLMRequest) -> LLMResult: ...
    # LLMResult = 成功(raw_json: str) | 失敗(error: LLMError)

class BedrockLLMClient:   # 正式用，手動 Demo 才連線
    region = "us-west-2"
    model_id = os.environ["BEDROCK_MODEL_ID"]   # 需求 21.2

class MockBedrockClient:  # 所有測試與開發用，不連 AWS（需求 23.4、12.8）
    def __init__(self, script: list[MockResponse]): ...
```

節流與重試策略（需求 21）：

- **節流**：記錄上一次請求開始的 `monotonic` 時間；下一次請求若距離 < 1.2 秒則 `sleep` 補足，確保相鄰兩次請求開始時間 ≥ 1.2 秒（需求 21.3、21.9）。
- **逾時**：每次請求逾時 10 秒（botocore read/connect timeout）（需求 21.10）。
- **重試**：失敗或逾時以指數退避重試，每則使用者回覆/貼上訊息最多重試 2 次（合計最多 3 次請求）（需求 21.4、21.12）。
- **總時間上限**：同一則訊息的請求加重試累計超過 20 秒即停止並回報失敗，交由對話引擎走備援（需求 21.11、12.2）。
- **快取**：以「請求內容雜湊」為鍵快取結果；相同內容直接回傳快取、不再送新請求（需求 21.5）。快取也使得重複的相同輸入具冪等性。
- **內容過濾**：送往 Bedrock 的內容不得含 165 名單 LINE ID 與 PaySim 資料（需求 21.8，由對話引擎在上游移除敏感片段保證）。

Converse API 以 tool use 強制輸出結構化 JSON：定義一個工具（例如名稱 `report_analysis`），其 input schema 要求 `reply`、`scam_type`、`stage`、`guessed_next_step`、`red_flags`、`confidence` 六個欄位；`scam_type` 以 enum 列出詐騙類型清單（需求 11.3）。

### ConversationEngine（對話引擎，需求 10、11、12、13）

管理一分鐘對話的生命週期：開場訊息、呼叫 LLM、正規化分析結果、備援、貼上訊息、輪次與貼上次數上限。

```python
class ConversationEngine:
    def start(self, risk: RiskResult) -> OpeningMessage: ...     # 固定模板，不呼叫 LLM
    def reply(self, user_text: str) -> Turn: ...                 # 使用者回覆 → 一個對話輪次
    def paste(self, pasted_text: str) -> PasteResult: ...        # 貼上訊息 → 不計輪次
    def normalize(self, raw: dict) -> LLMAnalysis: ...           # 正規化（冪等）
```

關鍵行為：

- **開場訊息（需求 10.2、10.3）**：固定模板，不呼叫 LLM，包含「這是你的錢，決定權在你」、`reasons[0]`、反教戰提問「現在有人在電話或 LINE 上指導你操作嗎？」。
- **對話輪次（需求 11.2、13.13）**：每則使用者回覆呼叫 LLM 一次並算一輪，最多 4 輪；貼上訊息觸發的回覆不算輪次。
- **正規化（需求 11.10、11.12、11.16）**：對「可解析且含六欄位」的結果，`scam_type` 不在清單→「不確定」、`confidence` 夾在 0.0–1.0；正規化具冪等性（再正規化不變）。
- **截斷（需求 11.13、11.17）**：手機顯示的 `reply` 取前 ≤ 3 句（以句末標點切分），且必為原 `reply` 的開頭連續部分；原文 ≤ 3 句時不變。
- **第 4 輪（需求 11.8、11.14、11.15）**：回覆引導使用者在三個大按鈕中決定；顯示後停用對話框與貼上入口並提示「請從下方按鈕選擇」，但三個大按鈕與「我已確認，仍要轉帳」連結仍可點按。
- **備援（需求 12）**：LLM 無效（解析失敗/缺欄位/逾時/網路/憑證/未設 `BEDROCK_MODEL_ID`）→ 以目前詐騙類型在劇本庫中「本場尚未使用」的第一個 `guard_questions` 產生備援；若類型為「不確定」或該類型已用完，改用通用問題（模板 ≥ 4 題），依序取本場未用過者；同一場對話不重複（需求 12.4、12.9、12.10、12.12）。備援回覆回應使用者回覆時算一輪（需求 12.11）。後台標示「備援回覆」、稽核標示為備援（需求 12.6、12.7）。
- **貼上訊息（需求 13）**：見下方 `LineIdMatcher`。每場最多 3 次；第 4 次拒絕且不呼叫 LLM（需求 13.15、13.17）。送往 Bedrock 前移除所有敏感片段（需求 13.3、13.10）。命中 165 時下一則回覆加上「你貼的 LINE ID 已被 165 通報過」，備援回覆也要加（需求 13.5）。

句子切分：以句末標點「。」「！」「？」與半形「!」「?」為界，連續標點視為同一邊界，切分後的每段（含標點）為一句。

### LineIdMatcher（165 比對器，需求 13、22.12）

```python
class LineIdMatcher:
    def extract_line_ids(self, text: str) -> list[str]: ...   # 抽出所有 LINE ID
    def match_165(self, ids: list[str]) -> list[str]: ...     # 本機比對，回傳命中的 ID
    def strip_sensitive(self, text: str) -> str: ...          # 移除敏感片段
```

- LINE ID 格式（設計定義）：候選 token 為 `@?[A-Za-z0-9][A-Za-z0-9._-]{3,19}`，且出現在 LINE 語境標記（`LINE`、`賴`、`line id`、`＠`、`@`）附近或為 `@handle`；抽出時去掉前綴 `@`/`＠` 後與名單比對（需求 13.1、13.9）。
- 敏感片段（設計定義）：LINE ID、電話（`09\d{2}[-\s]?\d{3}[-\s]?\d{3}`、`0\d{1,2}[-\s]?\d{6,8}`）、網址（`https?://\S+`、`www\.\S+`）、銀行帳號（連續 10–16 位數字），一律以「[已移除]」取代（需求 13.3、13.10）。
- 命中只把「有 LINE ID 命中 165」事實告訴 LLM，LINE ID 本身不送 Bedrock（需求 13.4、21.8）；稽核只記命中的 ID，不存原文（需求 13.8）。命中不升級為 BLOCK（需求 13.7）。

### DelayManager（延後管理器，需求 15、16、17）

管理延後中轉帳狀態機，使用 `SimClock` 計算確認時間與自動取消時間。

```python
class DelayManager:
    def delay(self, transfer, guessed_next_step: str | None) -> DelayedTransfer: ...
    def call_165(self, transfer) -> None: ...        # 維持延後中，不改期限
    def fast_forward_check(self, transfer) -> CheckPrompt: ...
    def answer(self, transfer, answer: str, choice: str | None) -> TransferStatus: ...
    def tick_auto_cancel(self) -> list[str]: ...      # 48 小時自動取消
```

狀態機（`轉帳狀態` ∈ 已送出 / 已取消 / 延後中 / 已擋下）：

```mermaid
stateDiagram-v2
  [*] --> 延後中: 延後24小時 / 對話或提示卡撥打165
  延後中 --> 延後中: 撥打165（期限不變）/ 專員確認是詐騙
  延後中 --> 已取消: 使用者取消 / 24h後答『有』取消 / 48h 自動取消
  延後中 --> 已送出: 24h後答『沒有』→仍要轉帳→再確認送出
  [*] --> 已擋下: BLOCK
```

- 進入延後：確認時間 = 按下當下模擬時間 + 24 小時；自動取消時間 = + 48 小時（需求 15.1）。
- 延後中按「撥打 165」維持延後中，不變更確認時間與 48 小時自動取消時間（需求 15.9）。
- 快轉到確認時間：先問「這段時間，對方有沒有再要你付其他費用？」（需求 17.1）。答「有」→「這就是昨天猜到的下一步」（無猜測時以安撫訊息取代），主要按鈕「取消」「撥打 165」（需求 17.2、17.10）；答「沒有」→「取消轉帳」「仍要轉帳」；仍要轉帳要再確認一次才送出（需求 17.3–17.5）。
- 48 小時仍未做最後決定 → 自動取消；**絕不自動送出**（需求 17.6、17.9）。
- 每次狀態變更寫稽核（需求 15.7、17.7、17.8）。
- 延後中畫面保留 AI 猜測的下一步；無猜測時以安撫訊息取代（需求 15.2、15.8）。

### SecondOpinionModel（模型第二意見，需求 19）

離線在筆電上以 PaySim（CC BY-SA 4.0）訓練 LightGBM，Demo 時載入模型檔推論，只在後台顯示分數與貢獻最大的 3 個特徵，不改變風險等級（需求 19.2）。

```python
class SecondOpinionModel:
    def available(self) -> bool: ...                 # 模型檔是否存在/可載入
    def predict(self, features: PaysimFeatures) -> SecondOpinion | None: ...
```

- **特徵對應（需求 19.5）**：只用 PaySim 具備的特徵——交易類型（固定 `TRANSFER`）、金額、來源帳戶轉帳前後餘額、模擬時間轉成的 `step`（小時）；PaySim 的收款方餘額欄位在 Demo 無對應，以 0 或缺值填入。
- **分數與等級（需求 19.1、19.7）**：模型輸出詐欺機率 0–1，乘 100 得 0–100 分；以與風險評分器相同門檻（LOW 0–29 / MEDIUM 30–59 / HIGH ≥ 60）換算模型第二意見等級。
- **前 3 特徵（需求 19.1）**：以 LightGBM `predict(pred_contrib=True)` 取各特徵貢獻，按絕對值取前 3。
- **建議人工複查（需求 19.3、19.8、19.9、19.10）**：只在風險等級與模型等級「相差兩級」（HIGH vs LOW 或 LOW vs HIGH）時顯示；相同或相差一級隱藏；風險等級為 BLOCK 時略過比較並隱藏。
- **模型缺失（需求 19.4）**：模型檔不存在或推論失敗 → 後台顯示「模型第二意見無法提供」，守門員系統照常完成轉帳流程。
- **授權（需求 19.6）**：README 註明 PaySim 出處與 CC BY-SA 4.0，PaySim 原始檔與訓練好的大型模型檔排除在 git 之外（放 `.gitignore`）。

### PlaybookLoader（劇本庫載入器，需求 22.7–22.11）

```python
class PlaybookLoader:
    def load(self, path: str) -> list[PlaybookEntry]: ...   # 驗證格式
    def dump(self, entries: list[PlaybookEntry]) -> str: ...  # 輸出 context.md 第 11 節格式 JSON
```

- 讀取並驗證 `data/scam_playbook.json`；格式錯誤/缺必要欄位時回報「錯誤欄位 + 所在劇本」訊息（需求 22.9）。
- 可輸出為 context.md 第 11 節格式 JSON，且 round-trip 等價（需求 22.10、22.11）。
- 正式劇本未完成前，repo 先放 1–2 筆同格式占位資料讓程式可跑（需求 22.7）。

### AuditLogger（稽核紀錄器，需求 20）

```python
class AuditLogger:
    def write(self, event: AuditEvent) -> None: ...   # append 一行 JSON
```

- 以 `SimClock` 時間為事件時間（需求 20.4）。
- 每事件序列化為單行 JSON append 到 `logs/audit.jsonl`；寫入 N 筆後，原有每行內容不變、總行數 +N（需求 20.1、20.7）。
- 每行可單獨解析為一個 JSON 物件（需求 20.6），序列化後再解析 round-trip 等價（需求 20.5）。

### 前端元件（需求 6、9、10、14、18、24）

單頁 HTML + 原生 JS，同一頁同時呈現三區（需求 24.6）：

- **Phone_UI（手機外框）**：轉帳表單（收款帳號、金額、用途、確認轉帳，需求 24.5）、成功/中風險提示卡/一分鐘對話/擋下/延後中/24 小時確認/模擬撥號/專員來電驗證等畫面。全繁體中文（需求 24.1）。
- **Demo_Control_Bar（控制列）**：A/B/C/D 情境按鈕、「模擬：通話中」開關、2–3 個建議回覆按鈕（其一為含 165 命中 LINE ID 的「老師」訊息）、「快轉 24 小時」。位於手機外框旁、手機畫面之外（需求 6.1）。
- **Back_Office_Panel（後台面板）**：即時顯示分數/等級/規則/理由、對話分析、延後中清單、反詐專員關懷、模型第二意見、165 紅旗、建議人工複查。每 1 秒輪詢 `GET /api/state`，事件後 2 秒內更新（需求 18.6）。

### HTTP API（前端 ↔ 後端）

| Method | Path | 用途 | 主要需求 |
| --- | --- | --- | --- |
| POST | `/api/scenario/{id}` | 載入情境 A/B/C/D：設使用者、模擬時間、表單、通話開關 | 1.1、5.2、5.3、6.3、6.9、6.10 |
| POST | `/api/demo/call-toggle` | 設定「模擬：通話中」開關 | 6.4、6.5 |
| POST | `/api/transfer/confirm` | 按「確認轉帳」→ 評分與分流，回傳 `RiskResult` 與下一畫面 | 7、8、9、10、14 |
| POST | `/api/conversation/reply` | 送出使用者回覆 → 一個對話輪次 | 11 |
| POST | `/api/conversation/paste` | 貼上對方訊息 → 165 比對、備援敏感片段移除 | 13 |
| POST | `/api/conversation/decision` | 取消 / 延後24小時 / 撥打165 / 我已確認仍要轉帳 / 再確認送出 | 10 |
| POST | `/api/delay/fast-forward` | 快轉 24 小時 → 回傳確認提問 | 17.1、5.4 |
| POST | `/api/delay/answer` | 回答「有/沒有」與後續選擇 | 17.2–17.5 |
| POST | `/api/delay/cancel` | 取消延後中轉帳 | 15.4 |
| POST | `/api/backoffice/care-call` | 反詐專員撥打關懷電話 → 手機顯示驗證畫面 | 16.1、16.2 |
| POST | `/api/backoffice/care-call/result` | 專員記錄三種通話結果之一 | 16.3、16.5、16.7、16.8 |
| GET | `/api/state` | 後台面板 + 手機畫面輪詢最新狀態（含延後中清單、第二意見） | 18 |

所有改變狀態的端點在回傳前都會呼叫 `AuditLogger`。後端維持單一 `SessionState`（目前使用者、模擬時間、目前轉帳、對話狀態、延後清單）。

---

## Data Models

以下為本機 JSON/CSV 檔與記憶體資料結構。所有資料皆為合成或公開資料，不含真實個資或真實銀行品牌（需求 22.2、24.4）。

### 帳戶 `data/accounts.json`（需求 22.1、22.3）

```json
{
  "accounts": [
    {
      "account_id": "user_chen",
      "owner": "小陳",
      "balance": 48000,
      "opened_days_ago": 900,
      "transfer_median_90d": 12000,
      "designated_accounts": [
        {"account_id": "landlord_001", "added_days_ago": 400}
      ]
    },
    {
      "account_id": "user_wang",
      "owner": "王阿姨",
      "balance": 158000,
      "opened_days_ago": 1500,
      "transfer_median_90d": 3000,
      "designated_accounts": [
        {"account_id": "mentor_acc", "added_days_ago": 3}
      ]
    }
  ],
  "payees": [
    {"account_id": "landlord_001", "opened_days_ago": 420, "distinct_senders_24h": 1, "is_watchlisted": false},
    {"account_id": "mentor_acc",   "opened_days_ago": 20,  "distinct_senders_24h": 2, "is_watchlisted": false},
    {"account_id": "seller_777",   "opened_days_ago": 180, "distinct_senders_24h": 14, "is_watchlisted": false},
    {"account_id": "scam_landlord","opened_days_ago": 9,   "distinct_senders_24h": 6, "is_watchlisted": true}
  ]
}
```

### 轉帳歷史 `data/transactions.json`（需求 22.1）

每筆記錄 `from_account`、`to_account`、`amount`、`sim_time`、`purpose`；用於判斷「第一次轉給此收款人」與呈現歷史。情境 A 的小陳→landlord_001 有多筆歷史；B/C/D 的收款帳號無歷史。

### 警示帳戶名單 `data/watchlist.json`（需求 22.3、22.4）

```json
{"accounts": [{"account_id": "scam_landlord", "reason": "已被通報為警示帳戶"}]}
```

必含情境 D 的收款帳號（需求 22.4）。

### 165 LINE ID 名單 `data/165_line_ids.csv`（需求 22.5、22.6、22.12）

CSV 欄位：`line_id,reported_date,category`。repo 內只放與真實名單同格式、內含明顯是假的 ID 的 Demo 名單，且包含情境 B「老師」訊息中的 LINE ID；真實名單 CSV 由 `.gitignore` 排除，README 寫明下載方式。

```csv
line_id,reported_date,category
fake_mentor_888,2026-01-02,假投資
test_scam_id_01,2026-01-03,假檢警
```

### 詐騙劇本庫 `data/scam_playbook.json`（需求 22.7、context.md 第 11 節）

陣列，每筆含 `scam_type`、`source_url`、`stages[]`、`next_step_predictions[]`、`guard_questions[]`。正式檔未完成前放 1–2 筆占位（至少含「假投資」，供情境 B 使用）。`scam_type` 使用詐騙類型清單名稱。

### LLMAnalysis（分析結果，需求 11、context.md 第 10 節）

```python
@dataclass
class LLMAnalysis:
    reply: str
    scam_type: str          # 詐騙類型清單之一，否則正規化為「不確定」
    stage: str
    guessed_next_step: str
    red_flags: list[str]
    confidence: float        # 正規化後夾在 0.0–1.0
```

「有效的分析結果」= 可解析、含六欄位、且經正規化（`scam_type` 入清單、`confidence` 夾範圍）。正規化具冪等性。

### RiskResult（風險結果，需求 7）

```python
@dataclass
class RiskResult:
    score: int               # 0–100
    level: str               # LOW / MEDIUM / HIGH / BLOCK
    reasons: list[str]       # 依貢獻由高到低排序
    hit_rules: list[str]     # 命中規則代碼（供後台顯示）
```

### 轉帳與延後中轉帳

```python
@dataclass
class Transfer:
    transfer_id: str
    from_account: str
    to_account: str
    amount: int
    purpose: str
    status: str              # 已送出 / 已取消 / 延後中 / 已擋下

@dataclass
class DelayedTransfer:
    transfer: Transfer
    confirm_time: datetime       # 按下 + 24h（模擬時間）
    auto_cancel_time: datetime   # 按下 + 48h（模擬時間）
    reasons: list[str]
    scam_type: str
    guessed_next_step: str | None
```

### SecondOpinion（第二意見，需求 19）

```python
@dataclass
class SecondOpinion:
    score: int                       # 0–100
    level: str                       # LOW / MEDIUM / HIGH
    top_features: list[tuple[str, float]]   # 貢獻最大的 3 個特徵
    needs_manual_review: bool
```

### AuditEvent（稽核事件，需求 20、context.md 第 13 節）

```python
@dataclass
class AuditEvent:
    sim_time: str                    # ISO8601，模擬時間
    event_type: str                  # score / enter_conversation / turn / paste_165_hit
                                     # / delay / care_call / fast_forward_answer
                                     # / send / cancel / auto_cancel / block
    transfer: dict                   # 交易內容（不含任何真實個資）
    score: int | None
    level: str | None
    reasons: list[str] | None
    entered_conversation: bool | None
    conversation_rounds: int | None
    llm_analysis: dict | None        # scam_type/stage/guessed_next_step/red_flags/confidence
    is_fallback: bool | None
    user_choice: str | None
    matched_line_ids: list[str] | None   # 僅命中的 ID；不存貼上原文
    care_call_result: str | None
```

每筆轉帳評估事件須含需求 20.2 的欄位；延後流程每一步各寫一事件（需求 20.3）。

---
## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system—essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

本節的屬性由需求的 FOR ALL 驗收條件轉換而來（prework 分析）。每條以通用量化陳述，供後續以 property-based testing 實作（Python：pytest + Hypothesis），且皆使用 `MockBedrockClient`，不呼叫真實 Bedrock。

### Property 1: 評分只依模擬時間且具決定性

*For all* 轉帳請求、帳戶資料與模擬時間，`RiskScorer.score` 對相同輸入恆產生相同的 `RiskResult`，且其結果只依模擬時間，不受電腦真實時鐘在兩次呼叫之間前進所影響。

**Validates: Requirements 5.1, 5.5, 7.11**

### Property 2: 分數值域

*For all* 轉帳請求，`RiskResult.score` 介於 0 至 100（含）之間。

**Validates: Requirements 7.10**

### Property 3: 單調性

*For all* 兩筆未命中警示帳戶名單、其他條件相同、但其中一筆多命中一項特徵的轉帳請求，多命中的那一筆的 `score` 不低於另一筆。

**Validates: Requirements 7.12**

### Property 4: 命中名單恆為 BLOCK

*For all* 收款帳號命中警示帳戶名單的轉帳請求，任意改變其他特徵後，`RiskResult.level` 恆為 BLOCK。

**Validates: Requirements 4.2, 7.7, 7.13**

### Property 5: 理由依貢獻排序

*For all* 轉帳請求，`RiskResult.reasons` 依其對應命中規則的權重貢獻由高至低排列（對應權重序列為非遞增）。

**Validates: Requirements 7.5**

### Property 6: 中高風險至少一條理由

*For all* 轉帳請求，若 `level` 為 MEDIUM 或 HIGH，則 `reasons` 至少包含一條理由。

**Validates: Requirements 7.6**

### Property 7: 分析結果 JSON 往返

*For all* 有效的分析結果（`LLMAnalysis`），將其序列化為 JSON 後再解析，得到等價的分析結果。

**Validates: Requirements 11.11**

### Property 8: 正規化合法且冪等

*For all* 可解析且包含六個欄位的分析結果（`scam_type` 與 `confidence` 可能越界），正規化後 `scam_type` 屬於詐騙類型清單、`confidence` 介於 0.0 至 1.0 之間，且對正規化結果再正規化一次時結果不變。

**Validates: Requirements 11.10, 11.12, 11.16, 12.13**

### Property 9: 回覆截斷為前綴且不超過 3 句

*For all* `reply` 文字，手機畫面顯示的內容是原 `reply` 開頭的連續部分且不超過 3 句；當原 `reply` 不超過 3 句時，顯示內容與原 `reply` 相同。

**Validates: Requirements 11.13, 11.17**

### Property 10: 任一 Bedrock 錯誤都走備援且對話可操作

*For all* `MockBedrockClient` 可模擬的錯誤（解析失敗、缺少欄位、逾時、網路中斷、憑證過期），對話引擎都在手機畫面顯示一則備援回覆，且一分鐘對話維持可操作。

**Validates: Requirements 12.2, 12.8**

### Property 11: 同場備援問題不重複

*For all* 一場一分鐘對話中的備援回覆序列，同一場對話使用的 `guard_questions` 與通用問題皆不重複。

**Validates: Requirements 12.12**

### Property 12: 抽出每一個嵌入的 LINE ID

*For all* 嵌入任意數量 LINE ID 的訊息，`LineIdMatcher` 抽出訊息中嵌入的每一個 LINE ID。

**Validates: Requirements 13.1, 13.9**

### Property 13: 送往 Bedrock 不含任何敏感片段

*For all* 嵌入任意數量 LINE ID、電話號碼、網址與銀行帳號的貼上訊息，對話引擎送往 Bedrock 的內容不含該訊息中嵌入的任何敏感片段。

**Validates: Requirements 13.3, 13.10, 21.8**

### Property 14: 對話輪次等於已回應的使用者回覆數

*For all* 使用者回覆與貼上訊息交錯的序列，對話輪次的數量等於該序列中已回應的使用者回覆數量（因此恆不超過 4）。

**Validates: Requirements 11.2, 13.12, 13.13**

### Property 15: 貼上觸發的 LLM 呼叫不超過 3 次

*For all* 使用者回覆與貼上訊息交錯的序列（含超過 3 則貼上訊息的序列），每場一分鐘對話中由貼上訊息觸發的 LLM 用戶端呼叫次數不超過 3。

**Validates: Requirements 13.15, 13.20**

### Property 16: 撥打 165 後狀態受限

*For all* 在一分鐘對話、中風險提示卡、擋下畫面或 24 小時後確認畫面按下「撥打 165」的操作，該筆轉帳按下後的轉帳狀態為「延後中」或「已擋下」。

**Validates: Requirements 15.10**

### Property 17: 未經明確確認不會送出

*For all* 未經使用者明確確認送出的快轉與無回應操作序列，延後中轉帳的轉帳狀態只停留在「延後中」或「已取消」。

**Validates: Requirements 17.6, 17.9**

### Property 18: 建議人工複查僅在相差兩級時出現

*For all* 風險等級與模型第二意見分數的組合，只有在風險等級為 HIGH 且模型第二意見等級為 LOW，或風險等級為 LOW 且模型第二意見等級為 HIGH 時（且風險等級非 BLOCK），才顯示「建議人工複查」。

**Validates: Requirements 19.3, 19.9, 19.10**

### Property 19: 稽核事件 JSON 往返

*For all* 稽核事件，將其序列化為一行 JSON 後再解析，得到等價的稽核事件。

**Validates: Requirements 20.5**

### Property 20: 每行稽核可單獨解析

*For all* 寫入後的 `logs/audit.jsonl`，每一行都能單獨解析為一個 JSON 物件。

**Validates: Requirements 20.6**

### Property 21: 附加寫入保留原有內容

*For all* 稽核事件序列，在寫入 N 筆新事件後，原有的每一行內容保持不變，且總行數增加 N。

**Validates: Requirements 20.7**

### Property 22: 相鄰 Bedrock 請求間隔不小於 1.2 秒

*For all* 連續的 LLM 呼叫序列，相鄰兩次 Bedrock 請求的開始時間（以真實經過時間計）間隔不小於 1.2 秒。

**Validates: Requirements 5.6, 21.3, 21.9**

### Property 23: 同一則訊息最多送出 3 次 Bedrock 請求

*For all* `MockBedrockClient` 的失敗與成功回應序列，LLM 用戶端對同一則使用者回覆或貼上訊息最多送出 3 次 Bedrock 請求。

**Validates: Requirements 21.4, 21.11, 21.12**

### Property 24: 劇本資料結構 JSON 往返

*For all* 有效的劇本資料結構，將其輸出為 JSON 再解析後，得到等價的劇本資料結構。

**Validates: Requirements 22.11**

---

## Error Handling

### 資料與組態載入

- **帳戶/轉帳/名單 JSON 缺失或格式錯誤**：啟動時載入，若檔案不存在或 JSON 無法解析，後端在啟動日誌明確報錯並拒絕提供評分服務，避免用錯誤資料跑 Demo。
- **劇本庫格式錯誤**（需求 22.9）：`PlaybookLoader` 回報「錯誤欄位 + 所在劇本」的訊息；Demo 以占位劇本（需求 22.7）保證程式可跑。
- **165 名單 CSV**：讀取失敗時，`LineIdMatcher.match_165` 視為無命中並記錄警告，不中斷對話。

### 轉帳表單輸入

- 金額非正整數、收款帳號空白、用途過長等無效輸入由 API 層以 400 回應並在手機畫面提示；不進入評分。

### Bedrock / LLM 錯誤（需求 12、21）

對話引擎對以下情況一律改用備援回覆，手機畫面照常顯示對話與三個大按鈕（需求 12.5、12.8）：

| 錯誤 | 偵測 | 處理 |
| --- | --- | --- |
| 回傳無法解析為 JSON / 缺六欄位 | 解析/schema 檢查 | 備援（需求 12.1） |
| 單次請求逾時（>10 秒） | botocore timeout | 重試（≤2 次），總時間 >20 秒則停止並備援（需求 21.10、21.11、12.2） |
| 網路中斷 / AWS 憑證過期 | botocore 例外 | 備援（需求 12.2） |
| `BEDROCK_MODEL_ID` 未設或找不到憑證 | 啟動/呼叫前檢查 | 該場對話每次呼叫都以備援取代（需求 12.3） |
| `scam_type` 越界 / `confidence` 越界 | 正規化 | 夾正後照常顯示 reply（需求 11.10、11.12） |
| `reply` 超過 3 句 | 截斷 | 顯示前 3 句、保留分析（需求 11.13） |

備援選題：目前詐騙類型的未用 `guard_questions` → 通用問題（≥4 題）→ 皆不重複（需求 12.4、12.9、12.10、12.12）。

### 模型第二意見（需求 19.4）

模型檔不存在或推論丟出例外時，`SecondOpinionModel.predict` 回傳 `None`，後台顯示「模型第二意見無法提供」，轉帳流程照常完成。

### 延後狀態機（需求 17）

- 快轉或無回應都不會自動送出；48 小時到期只會自動取消（需求 17.6、17.9）。
- 對已是終態（已送出/已取消/已擋下）的轉帳重複操作時，狀態機維持原狀態並記錄一筆稽核。

### 稽核寫入

- 寫入 `logs/audit.jsonl` 採 append 模式；若目錄不存在則先建立。寫入失敗記錄警告但不中斷使用者流程（Demo 連續性優先）。

---

## Testing Strategy

遵守 context.md 第 7 節：單元與開發測試一律使用 `MockBedrockClient`，**不呼叫真實 Bedrock**（需求 23.4、23.5）。測試分三層。

### 1. Property-based 測試（pytest + Hypothesis）

- 每條「Correctness Properties」對應**一個** property-based 測試。
- 每個 property 測試至少執行 **100 次** 迭代（Hypothesis `max_examples≥100`）。
- 每個測試以註解標註來源，格式：
  `# Feature: pre-transfer-fraud-gatekeeper, Property {number}: {property_text}`
- 生成器重點涵蓋邊界（需求 7.3 深夜時段邊界 23:00/06:00、`confidence` 的 0.0/1.0、空字串 reply、0 個與多個 LINE ID、超過 3 則貼上、48 小時邊界）。
- 選用 Hypothesis（Python 生態成熟的 PBT 函式庫），不自行實作 PBT 框架。
- 需要 Bedrock 行為的屬性（Property 10、15、23）以 `MockBedrockClient` 腳本化成功/失敗回應；時間相關屬性（Property 22）注入可控的 monotonic 假時鐘，驗證節流邏輯而非真的 sleep。

對應關係：Property 1↔5.5/7.11、2↔7.10、3↔7.12、4↔7.13、5↔7.5、6↔7.6、7↔11.11、8↔11.16、9↔11.17、10↔12.8、11↔12.12、12↔13.9、13↔13.10、14↔13.13、15↔13.20、16↔15.10、17↔17.9、18↔19.10、19↔20.5、20↔20.6、21↔20.7、22↔21.9、23↔21.12、24↔22.11。

### 2. 範例單元測試（pytest）

聚焦具體範例、邊界與錯誤條件，避免以大量單元測試取代 property 測試：

- **四筆情境評分**：A=LOW（0 分、無理由）、B=HIGH（理由含指定三條且排序正確）、C=MEDIUM（兩特徵、35 分、不升 HIGH）、D=BLOCK（需求 1.2、2.3/2.4、3.3/3.4、4.2）。
- **正規化與截斷**：`scam_type` 越界→不確定、`confidence` 夾範圍、reply 超 3 句截斷（需求 11.10、11.12、11.13）。
- **備援選題順序**：guard_questions 用完改通用問題、不重複（需求 12.4、12.9）。
- **貼上上限**：第 4 次貼上被拒且不呼叫 LLM、入口停用但對話框/大按鈕可用（需求 13.16、13.17、13.19）。
- **劇本載入錯誤訊息**：缺欄位時指出欄位與劇本（需求 22.9）。
- **第二意見建議人工複查**三組對照（相同/相差一級/相差兩級）與模型缺失（需求 19.3、19.4、19.8）。

### 3. 流程/整合測試（pytest，仍用 Mock Bedrock）

以後端 API 串起整條流程，驗證情境腳本與稽核序列：

- **情境 B 全流程**：確認轉帳→HIGH→開場（不呼叫 LLM）→對話輪次→貼上命中 165（下一則提到「已被 165 通報過」、後台新增紅旗）→延後中→快轉 24 小時→答「有」→顯示「這就是昨天猜到的下一步」→取消；斷言稽核事件依序寫入（需求 2.5–2.17、20.3）。
- **撥打 165 各入口**：對話/提示卡/擋下/24h 後，驗證狀態與模擬撥號畫面（需求 15.10、10.17、14.5）。
- **專員關懷電話**：手機顯示驗證畫面、三種結果記錄、確認詐騙後維持延後中（需求 16）。
- **48 小時自動取消**：快轉無回應→自動取消、絕不自動送出（需求 17.6）。
- **後台更新**：事件後 `GET /api/state` 於 2 秒內反映（需求 18.6）。

### 4. 安全與組態檢查（smoke）

- 確認 `.env` 在 `.gitignore`、repo 僅有 `.env.example`、無任何 AWS 金鑰（需求 23.1–23.3）。
- 確認測試套件注入 `MockBedrockClient`，無任何測試連線 AWS（需求 23.4）。
- 評分效能冒煙測試：單次評分 < 1 秒（需求 7.9）。

### 測試不使用 PBT 的部分

UI 佈局與文字、按鈕存在與點按狀態、繁體中文與「示範銀行」品牌、API 佈線與後台即時顯示等（需求 6、9、10、14、16、18、24）不具「對所有輸入皆成立」的通則，改以範例/整合測試與人工 Demo 驗證。IaC/部署不在範圍內，故無相關測試。
