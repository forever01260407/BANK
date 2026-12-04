# 早上檢查清單（依順序做）

> 草稿。昨晚 Kiro 只讀寫檔案，沒有跑任何測試（除了誤送一個無害的 `echo` 指令，見回報），所以第 1 步一定要先做。

## 1. 跑一次 verify，讀結果

在 repo 根目錄的 PowerShell：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify.ps1
```

打開 `logs\verify.txt`，逐段確認：

- [ ] `generate_data` 的 `exit=0`，下面一行 `DATA_UNCHANGED=True`
- [ ] `check_secrets` 印「未發現金鑰」、`exit=0`
- [ ] `datetime.now in app/` 印 `none`（這一段的 `exit=1` 是正常的：沒找到任何一行）
- [ ] `pytest` 最後一行是 `N passed`，沒有 `failed` 或 `error`；`exit=0`
- [ ] 最後一行是 `ALL_DONE`

有測試失敗時：把 `logs\verify.txt` 的 `pytest` 段落整段貼給 Kiro 修，修完再跑一次 verify。

這一輪新增或修改的測試：`tests/test_state_api.py`、`tests/test_audit_sequences.py`、`tests/test_second_opinion.py`、`tests/test_train_second_opinion.py`、`tests/test_playbook_content.py`、`tests/test_ui_text.py`、`tests/test_perf_smoke.py`、`tests/properties/test_p18_manual_review.py`，以及 `tests/test_playbook_loader.py`（劇本庫擴充成五筆，原本「1–2 筆」的斷言改成「至少 1 筆」）。

## 2. 啟動網頁，手動跑 A–D

```powershell
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --port 8000
```

- [ ] 終端機印出 `LLM：Mock`、`165 名單：Demo 假名單 ...`、`模型第二意見：模型未載入（...）`
- [ ] 打開 <http://127.0.0.1:8000/>，照 [demo-script.md](demo-script.md) 第 2 節跑 A、C、D、B
- [ ] 後台面板六區都有更新：評分（分數、等級色塊、命中規則、理由）、一分鐘對話分析（每輪一張卡，備援時有「備援回覆」標籤）、165 命中紅旗、最後決定與轉帳狀態、延後中清單與關懷電話紀錄、模型第二意見（目前顯示「模型第二意見無法提供」）
- [ ] B 跑完時後台同時看得到：100 分 HIGH、8 條理由（第一條是 50 倍）、假投資、猜測的下一步、165 紅旗、最後決定「取消」
- [ ] 一分鐘對話的三個大按鈕在底部、從開場就看得到；「我已確認，仍要轉帳」是小字連結
- [ ] 在投影解析度下看一次（瀏覽器縮放 80–90%）；Ctrl+F 搜尋「華南」找不到
- [ ] 打開 `logs\audit.jsonl`：每行一個 JSON，看得到 `score`、`block`、`turn`、`paste_165_hit`、`delay`、`fast_forward_answer`、`cancel` 等事件，沒有貼上的原文

## 3. 決定要不要 commit／push

- [ ] `git status`：確認看不到 `.env`、`logs/`、`data/raw/`、`models/`
- [ ] `python scripts/check_secrets.py` 印「未發現金鑰」
- [ ] 看過這一輪的變更（`git diff`），新檔案包括：`app/second_opinion.py`、`scripts/train_second_opinion.py`、`README.md`、`docs/*.md`、上面列的新測試
- [ ] 決定 commit 訊息，例如「後台面板、模型第二意見、稽核補齊、劇本庫草稿、README」
- [ ] push 前再確認一次：**金鑰只在 `.env`，`.env` 不進 git**
- [ ] tasks.md 的勾選由你們確認後自己勾（Kiro 沒有改 tasks.md）

## 4. 永恆：CloudShell 查模型 ID

- [ ] 照 [cloudshell-model-id.md](cloudshell-model-id.md) 在 us-west-2 查 Sonnet 5.5 的推論設定檔 ID，只送一次 converse 測試
- [ ] 把 ID 填進 Demo 機 `.env` 的 `BEDROCK_MODEL_ID`，回報團隊，更新 context.md 第 18 節
- [ ] 查不到或太慢：用 `us.anthropic.claude-haiku-5-5`

## 5. 佑堂的兩個人工任務

- [ ] **任務 12.1**：從 data.gov.tw 下載 165 詐騙 LINE ID 公開資料，存成 `data/raw/165_line_ids_real.csv`（不 commit）。把下載網址、更新日期、CSV 欄位名稱交給茂杰寫進 README「165 名單」一節（目前寫「待佑堂提供」）。存好後重啟後端，終端機會顯示真實名單的筆數。
- [ ] **任務 16.1**：照 [playbook-review-checklist.md](playbook-review-checklist.md) 把 `data/scam_playbook.json` 的 `evidence` 換成 165 原文引用、`source_url` 換成真實出處，清理人名、電話、帳號、LINE ID、網址與具體金額。改完請茂杰或佑軍跑檢查清單第 3 節的指令。
- [ ] 簡報數字查證：見 [pitch-outline.md](pitch-outline.md) 第 3 節，查不到的就拿掉。

## 6. （選做）訓練模型第二意見

有人有空又能下載 PaySim 時：

```powershell
python scripts/train_second_opinion.py --input data/raw/<PaySim 檔名>.csv
```

完成後重啟後端，終端機顯示 `模型第二意見：已載入`，後台每筆轉帳都有模型分數與 3 個特徵；手機畫面與等級和沒有模型時完全相同。沒做也不影響 Demo。

## 7. 任務 19：真實 Bedrock 彩排

依 tasks.md 任務 19：

- [ ] 茂杰在 Demo 機 `.env` 設 `LLM_BACKEND=bedrock`、`BEDROCK_MODEL_ID` 與金鑰，用 README 的指令載入後啟動
- [ ] 先跑 A、C、D，確認終端機沒有任何 Bedrock 請求
- [ ] 跑完整的 B：最多 4 輪回覆加 1 次貼上；每輪都看得到「輸入中」；看得到猜測的下一步與「你貼的 LINE ID 已被 165 通報過」
- [ ] 檢查 Sonnet 的回覆：每則不超過 3 句、只問 1 個問題、沒有「你被騙了」；不符合時交給佑軍調整 prompt，再用 Mock 跑 `python -m pytest -q`
- [ ] 備援演練：拿掉 `BEDROCK_MODEL_ID` 重啟（或關 Wi-Fi），送一則回覆，看到備援問題與「備援回覆」標籤，B 的延後、快轉、取消照常完成
- [ ] 每次彩排 Bedrock 請求不超過 6 次；全部在 12/4 17:30 繳交前完成，錄好 Demo 影片
