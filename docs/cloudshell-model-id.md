# 在 CloudShell 查 Sonnet 5.5 的模型 ID（給永恆）

> 草稿。目的：找出 Claude Sonnet 5.5 在 us-west-2 的推論設定檔（inference profile）ID，填進 Demo 機 `.env` 的 `BEDROCK_MODEL_ID`。這份文件**不提供 ID**，一定要從指令輸出照抄。已驗證可用的備案是 `us.anthropic.claude-haiku-5-5`（context.md 第 7 節）。
>
> 用量規定：Bedrock 每秒少於 1 個請求。下面的測試只送 **1 次**，不要寫迴圈，也不要重複狂按。

## 1. 開 CloudShell

1. 用活動提供的方式登入 AWS 主控台。
2. 右上角區域選 **美國西部（奧勒岡）us-west-2**。
3. 點上方工具列的 CloudShell 圖示（`>_`），等終端機出現。

## 2. 列出 Anthropic 的推論設定檔

```bash
aws bedrock list-inference-profiles --region us-west-2 \
  --query "inferenceProfileSummaries[?contains(inferenceProfileId, 'anthropic')].[inferenceProfileId, inferenceProfileName, status]" \
  --output table
```

- 在表格裡找名稱含 **Sonnet** 且版本是 **5.5** 的那一列，`status` 應該是 `ACTIVE`。
- 第一欄就是要用的 ID，通常以 `us.` 開頭（和備案的 Haiku ID 同一種格式）。整串照抄，不要自己改字。
- 只想看 Sonnet：把 `'anthropic'` 改成 `'sonnet'`。
- 表格是空的：先確認區域是 us-west-2；再用下面的指令看帳號能用哪些 Anthropic 基礎模型：

  ```bash
  aws bedrock list-foundation-models --region us-west-2 --by-provider anthropic \
    --query "modelSummaries[].[modelId, modelName]" --output table
  ```

  有些模型不能直接用基礎模型 ID 呼叫，要用推論設定檔 ID（上一個指令）。

## 3. 只送一次 converse 測試

把 `<貼上 ID>` 換成上一步抄下的 ID：

```bash
aws bedrock-runtime converse --region us-west-2 \
  --model-id "<貼上 ID>" \
  --messages '[{"role":"user","content":[{"text":"請用一句繁體中文跟我打招呼。"}]}]' \
  --inference-config '{"maxTokens":100}'
```

- 成功：會印出 JSON，`output.message.content[0].text` 是一句中文，另外有 `usage` 與 `metrics.latencyMs`。記下 `latencyMs`，Sonnet 比 Haiku 慢，對話畫面有「輸入中」提示。
- `AccessDeniedException`：這個帳號沒有開這個模型的使用權限，找主辦或改用 Haiku 備案。
- `ValidationException`（提到 on-demand throughput 或 inference profile）：用的是基礎模型 ID，改用第 2 步的推論設定檔 ID。
- `ThrottlingException`：等幾秒再試一次，不要連續重試。

## 4. 填進 Demo 機

1. 在 Demo 機 repo 根目錄的 `.env`（不是 `.env.example`）設定：
   - `LLM_BACKEND` 設成 `bedrock`
   - `BEDROCK_MODEL_ID` 設成第 2 步的 ID
   - 三個 AWS 金鑰欄位填活動提供的臨時金鑰（`AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY`、`AWS_SESSION_TOKEN`）
2. 用 README「設定」一節的指令把 `.env` 載入成環境變數，再啟動 `uvicorn app.main:app --port 8000`。
3. 終端機應顯示 `LLM：Bedrock（us-west-2，模型 ID 已設定）`。
4. 跑一次情境 B、只送一則回覆，看到真的 AI 回覆就停（任務 9.2 第 3 步）。
5. 把查到的 ID 回報團隊，並請團隊更新 context.md 第 18 節。
6. commit 前執行 `python scripts/check_secrets.py`，看到「未發現金鑰」才 push。**`.env` 絕不 commit。**

## 5. 查不到或太慢時

- 改用已驗證的 `us.anthropic.claude-haiku-5-5`：把 `BEDROCK_MODEL_ID` 換成它，重新載入環境變數並重啟。
- 現場網路不穩：見 [demo-script.md](demo-script.md) 的備援計畫，改回 `LLM_BACKEND=mock`。
- AWS 環境 12/4 21:00 關閉，所有東西都不要只存在 AWS 上。
