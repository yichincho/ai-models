# ai-models

所有專案共用的 AI 型號清單和呼叫程式，支援 Gemini、NVIDIA、DeepSeek。

- **`models.json`**：每家廠商的候選型號（排在前面的優先），以及上次檢查的結果（`ok` / `busy` / `fail`、原因、回應時間）。App 啟動時從這裡讀，有新型號時只改這個檔，App 不用重新編譯。
- **`scripts/probe.py`**：對每個型號送一句「Reply with OK.」，把結果寫回 `models.json`；也會列出金鑰看得到、但還沒加進清單的新型號（`discovered`）。
- **`.github/workflows/probe.yml`**：每週一自動檢查一次，也可以到 Actions 手動按 **Run workflow**。
- **`kotlin/`**：從 english_BBC 抽出來的呼叫程式（`AiClient.kt`、`AiCatalog.kt`），附測試，可以直接複製到其他 Kotlin / Android 專案。
- **`.claude/skills/ai-model-check/`**：給 Claude 的流程說明。之後說「**請檢查模型**」，Claude 就會照著查新型號、更新清單、跑檢查、回報結果。

## 第一次設定

到 repo 的 **Settings → Secrets and variables → Actions → New repository secret**，加入：

| Secret 名稱 | 金鑰 |
| --- | --- |
| `GEMINI_API_KEY` | Google AI Studio |
| `NVIDIA_API_KEY` | build.nvidia.com |
| `DEEPSEEK_API_KEY` | platform.deepseek.com |

沒有設定的那一家會被略過，清單維持原樣。

**NVIDIA 不設金鑰也能檢查**（不想把金鑰放到 GitHub 時）：

- 模型清單用 NVIDIA 公開的 `/v1/models`。
- 不帶金鑰送一句話：模型還在會回 401（標成 `unknown`，App 照樣能選），已下架會回 410／404（標成 `fail`，附下架日期）。
- 「是否免費」用 NVIDIA 公開的模型目錄（`freeCatalogUrl`，就是 build.nvidia.com 上「Free Endpoint」篩選的資料）。每個型號會多一個 `free` 欄位；不再免費的標成 `fail`；新出現的免費聊天模型列在 `discovered`。
- 只有「實際對話是否成功、回應多快」需要金鑰才測得到。

## 在其他專案使用

- **即時調用端點**：`https://raw.githubusercontent.com/yichincho/ai-models/main/models.json`
- **主要調用專案**：[english_BBC](https://github.com/yichincho/english_BBC) 在 App 啟動時即透過 `AiCatalog.kt` 直接線上拉取本清單，模型變動時無需重新發布 APK。
- **Kotlin / Android**：複製 `kotlin/src/main/kotlin/ai/models/` 裡的兩個檔案，並把 `models.json` 放一份在 App 裡當離線備用。用法見 `SKILL.md` 的 B 段。
- **其他語言**：可照 `AiClient` 寫法改寫成 Python / JS。
- **AI 助手維護指令**：在任何專案中隨時只要對 AI 說：
  > **「幫我更新 ai-models」** 或 **「幫我檢查目前最新可用的免費模型」**

  AI 即會自動盤點並更新本清單，推送到 GitHub 後所有串接的專案將自動生效。

## 開發

```bash
python3 -m unittest discover tests      # probe 腳本（用假的伺服器，不需要網路）
./gradlew :kotlin:test                  # Kotlin 呼叫程式
python3 scripts/probe.py                # 真的檢查（需要設好環境變數裡的金鑰）
```
