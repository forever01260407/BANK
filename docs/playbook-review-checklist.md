# 詐騙劇本庫審核清單（給佑堂，任務 16.1）

> 草稿。`data/scam_playbook.json` 目前的五筆劇本（假投資、假檢警、假交友投資、解除分期、網購）是團隊依公開防詐宣導的一般常識自己寫的，**不是 165 原文**。所以每個 `evidence` 都是「待佑堂補上 165 原文引用」，每個 `source_url` 都是 `https://example.invalid/待補`。請依下面的步驟換成有出處的內容。

## 1. 要換掉的欄位

每一筆劇本都要檢查：

| 欄位 | 現在的值 | 要換成 |
| --- | --- | --- |
| `source_url` | `https://example.invalid/待補` | 這筆劇本主要參考的 165 宣導文章或案例網址（整筆一個）。這是全檔案唯一可以出現網址的地方。 |
| `stages[].evidence` | 待佑堂補上 165 原文引用 | 165 原文中能支持這個階段的一句話（照抄原文，但要先依第 2 節清理）。 |
| `next_step_predictions[].evidence` | 待佑堂補上 165 原文引用 | 165 原文中能支持這個「下一步」預測的一句話。 |

也請順便看過這些欄位，和原文說法不一致時可以改寫：`stages[].name`、`what_happens`、`typical_phrases`、`red_flags`、`next_step_predictions[].when`／`predict`、`guard_questions`。

找不到原文支持的階段或預測，可以刪掉，但請保留下面這些，程式和測試會用到：

- 第 1 筆必須是「假投資」（情境 B 用它；載入器的錯誤訊息測試也以第 1 筆為準）。
- 「假投資」的階段名稱要保留「要求保證金」（Mock 對話腳本的 `stage` 用這個名稱）與「小額獲利」。
- 「假投資」要保留這一條預測（文字不要改）：`when`：「老師說要先繳保證金才能出金」；`predict`：「繳了之後還會再以稅金、解凍費等名目要求匯款」。
- 「假投資」的第一個 `guard_questions` 要保留「有人叫你不要告訴家人或銀行嗎？」，而且至少要有 3 題。
- 第 2 筆劇本至少要有一條 `next_step_predictions`。

## 2. 清理規則（context.md 第 7 節）

165 縣市案例在送進 AWS（例如交給 Fable 整理）之前，以及寫進劇本庫之前，都要先清理：

- 刪掉人名（包括「王姓婦人」這類可以推回本人的寫法，改成「一位民眾」）。
- 刪掉電話號碼。
- 刪掉銀行帳號、虛擬帳號。
- 刪掉 LINE ID、社群帳號、`@` 開頭的帳號。
- 刪掉網址（`source_url` 除外）。
- 具體金額改成模糊描述，例如「新臺幣 35 萬元」改成「數十萬元」，「每次 2 萬」改成「一筆錢」。
- 不要出現任何真實銀行名稱，用「銀行」代替。

其他規則：

- `scam_type` 只能用這六個名稱：假投資、假交友投資、假檢警、解除分期、網購、不確定（劇本裡不要用「不確定」）。
- `guard_questions` 必須是問句（以「？」結尾），問的是「詐騙劇本會叫人隱瞞的事」，例如「有人叫你不要告訴家人或銀行嗎？」。不要有指責語氣，例如「你被騙了」「你怎麼會相信」。
- 同一筆劇本的 `guard_questions` 不要重複。
- 檔案必須是 UTF-8 的 JSON 陣列，欄位名稱與 context.md 第 11 節相同，不要加其他欄位（`stages[].order` 是整數，其他都是字串或字串陣列）。

## 3. 確認檔案可以載入

佑堂不用寫程式，請交給茂杰或佑軍在 repo 根目錄執行：

```powershell
.\.venv\Scripts\Activate.ps1
python -c "from app.playbook import PlaybookLoader; print(len(PlaybookLoader().load('data/scam_playbook.json')))"
```

- 印出數字（劇本筆數）就是格式正確。
- 格式錯誤時會印出錯在哪一筆、哪個欄位，例如「第 2 筆劇本（scam_type=假檢警）的 stages[1] 缺少必要欄位 evidence」。照訊息修正後再跑一次。

接著跑劇本相關的測試（會檢查第 2 節的清理規則和第 1 節要保留的內容）：

```powershell
python -m pytest tests/test_playbook_loader.py tests/test_playbook_content.py -q
```

最後跑一次全部測試：`python -m pytest -q`。

## 4. 人工檢查（用文字編輯器）

- [ ] 搜尋 `http`：只出現在 `source_url`。
- [ ] 搜尋 `09`、`02-`、`@`：沒有電話或帳號。
- [ ] 搜尋「元」「萬」：沒有具體金額。
- [ ] 每筆都有 `guard_questions`，而且每題都是問句。
- [ ] 每個 `evidence` 都是原文引用句，不再是「待佑堂補上 165 原文引用」。
- [ ] 每個 `source_url` 都不再是 `https://example.invalid/待補`。
- [ ] 送進 AWS 的版本已經清理過；原始未清理的文字只留在自己的筆電。
