# Live Subtitle Overlay — SPEC

即時語音翻譯字幕工具。講者說話 → 辨識 → 翻譯 → 以透明字幕層疊在**任何**全螢幕軟體上（PPT 放映、PDF 全螢幕、影片播放器）。另提供 QR 觀眾頁，讓觀眾用手機選擇自己的語言。

## 0. 需求摘要（已確認）

| 項目 | 決定 |
|---|---|
| 形式 | 獨立工具，蓋在任何軟體上，不綁特定簡報軟體 |
| 平台 | Windows 優先；macOS 也要支援（架構從一開始就跨平台，Mac 版後做） |
| 投影顯示 | **只顯示譯文**（不顯示原文） |
| 觀眾頁 | QR 掃碼，手機自選語言（日文或其他），與投影語言獨立 |
| 講者語言 | 固定，開講前手動指定（提高辨識率，不做自動偵測） |
| 翻譯語言 | 預設 zh-TW / en / ja，可擴充；投影語言可在講中快速切換 |
| 引擎 | 離線／混合（本機辨識＋雲端翻譯）／雲端，可切換；預設「自動」依硬體選擇；雲端失敗時自動退回離線 |
| 字幕外觀 | 位置、字體、大小、顏色等皆可自訂，存成設定檔 |

## 1. 架構

```
┌──────────────────────────── 講者筆電 ────────────────────────────┐
│                                                                  │
│  麥克風 ─▶ core (Python 3.12, FastAPI)                            │
│            ├─ audio: sounddevice 擷取 16kHz mono                  │
│            ├─ vad:   silero-vad 切句                              │
│            ├─ engines/                                            │
│            │   ├─ asr/   faster-whisper | sherpa-onnx | azure | openai
│            │   ├─ mt/    ollama | deepl | openai | anthropic | azure
│            │   └─ e2e/   azure_speech_translation | openai_realtime_translate
│            ├─ pipeline: 句段管理（partial → final）、多語 fan-out  │
│            ├─ ws hub:   /ws/overlay  /ws/control  /ws/audience     │
│            ├─ store:    SQLite（append-only 紀錄）                 │
│            └─ web/:     overlay.html  control.html  audience.html │
│                                                                  │
│  shell (Electron)                                                │
│   ├─ 啟動並監控 core 子程序                                        │
│   ├─ Overlay 視窗：透明、無邊框、點擊穿透、最上層，放在指定螢幕      │
│   ├─ 控制台視窗：一般視窗，載入 /control                            │
│   ├─ 系統匣圖示、全域快捷鍵                                        │
│   └─ 選擇顯示器（投影機那一路）                                     │
└──────────────────────────────────────────────────────────────────┘
          │ LAN（同網段 / 筆電熱點 / 旅行路由器）
          ▼
     觀眾手機 /a/<session>   ← M4 加入雲端中繼（relay）模式
```

### 為什麼這樣分
- **Electron 只負責視窗**：透明、點擊穿透、置頂到全螢幕之上，這幾件事 Electron 有現成 API，兩個平台都能做（`setAlwaysOnTop(true,'screen-saver')`、`setIgnoreMouseEvents(true)`、macOS `setVisibleOnAllWorkspaces(true,{visibleOnFullScreen:true})`）。
- **辨識、翻譯都在 Python**：faster-whisper、silero-vad、各家 SDK 都是 Python 生態系，也符合 FastAPI + 靜態 HTML 的慣用堆疊。
- **字幕用 HTML/CSS 畫**：字體、描邊、陰影、底框都直接用 CSS 做，投影字幕和觀眾頁共用同一套渲染元件。

## 2. 引擎

### 2.0 引擎模式與硬體預設
| 模式 | 辨識 | 翻譯 | 適合 |
|---|---|---|---|
| 自動（預設） | 依硬體等級選下列其一 | | 換電腦不用改設定 |
| 離線 | faster-whisper | Ollama | 有 NVIDIA 顯卡（≥6GB）或 Apple Silicon |
| 混合 | faster-whisper | DeepL 等雲端 MT | 顯卡弱或只有 CPU：本機 LLM 翻譯太慢 |
| 雲端 | e2e（Azure Speech Translation 等） | | 不想吃本機效能；需要網路與費用（M2） |

- 啟動時偵測硬體（`core/hw.py`：作業系統、架構、CPU、記憶體、NVIDIA 顯卡與 VRAM、CUDA 能否使用），對應到等級（`core/engines/presets.py`）：
  `nvidia_high`（≥10GB：turbo float16＋qwen3:8b，離線）、`nvidia_mid`（6–10GB：turbo int8_float16＋qwen3:4b，離線）、`nvidia_low`（<6GB：建議混合）、`apple_silicon`（mlx-whisper large-v3-turbo＋qwen3:8b／4b；離線）、`cpu`（small/base int8、關閉 partial 翻譯；建議混合）。
- 設定檔裡值為 `"auto"` 的引擎參數才由預設填入，手動指定的值優先。
- 選定的模式無法使用時（例如混合模式沒有 DeepL 金鑰）自動往離線退，控制台顯示原因。
- 控制台可即時切換模式（重新載入引擎，句段編號延續）。

### 2.1 兩種管線
1. **串接式（cascade）**：ASR adapter → MT adapter。離線模式一定走這種。
2. **端對端（e2e）**：一個服務同時回傳原文和譯文。
   - Azure Speech Translation：串流輸入，回傳中間結果和最終結果，一次可直接翻成 2 個目標語言；超過 2 個語言的部分交給 MT adapter 補。
   - OpenAI gpt-realtime-translate：串流語音翻譯，回傳譯文 transcript delta（也會回傳語音，本專案不使用）。
   - 觀眾要求的語言如果不在 e2e 支援的範圍內，一律交給 MT adapter fan-out。

### 2.2 Adapter 介面（`core/engines/base.py`）
```python
class ASREngine(Protocol):
    async def start(self, source_lang: str, hints: list[str]) -> None: ...
    async def feed(self, pcm16: bytes) -> None: ...          # 16kHz mono
    def events(self) -> AsyncIterator[ASREvent]: ...         # partial / final
    async def stop(self) -> None: ...

class MTEngine(Protocol):
    async def translate(self, text: str, src: str, tgt: str,
                        context: list[str], glossary: Glossary) -> str: ...

class E2EEngine(Protocol):  # 同時產生 ASREvent 與譯文
    ...
```
新增引擎只要新增一個 adapter 檔並登記到 `registry.py`，pipeline 和 UI 都不用改。

### 2.3 首批引擎
| 類型 | 離線 | 雲端 |
|---|---|---|
| ASR | **faster-whisper**（預設 large-v3-turbo；Win 有 NVIDIA 用 CUDA float16，否則 CPU int8 搭配較小模型）；選配 sherpa-onnx（SenseVoice / 串流 paraformer，中文低延遲） | Azure Speech、OpenAI 串流轉錄 |
| MT | **Ollama**（Qwen 系列，型號寫在設定檔，依硬體選大小） | DeepL、OpenAI、Anthropic、Azure Translator |
| E2E | — | **Azure Speech Translation**（雲端預設）、OpenAI realtime translate |

- 講者語言固定：一律把 `source_lang` 傳給引擎（Whisper `language=`、Azure `speech_recognition_language`），不用自動偵測。
- VAD 使用 faster-whisper 內附的 Silero ONNX 模型，以 onnxruntime 執行（不需要 torch）。
- Whisper 串流做法：VAD 切出語音區段後，區段進行中每 ~0.8s 重新解碼一次產生 partial，採 LocalAgreement（連續兩次結果相同的前綴視為穩定）；VAD 判定靜音 ≥ `final_silence_ms`（預設 500ms），或區段長度超過 `max_segment_s`（預設 12s）時送出 final。

### 2.4 自動退回（fallback）
- 雲端模式下可設定「離線待命」（預先載入離線模型）。
- 雲端連線錯誤、驗證失敗，或 `cloud_timeout_ms`（預設 4000）內沒有任何事件 → 自動切到離線引擎，控制台和 overlay 角落顯示小圖示，事件寫入 log。
- 網路恢復後**不**自動切回，由講者手動切回，避免講到一半字幕風格跳動。

### 2.5 術語表（glossary）
- 每個設定檔一份 `glossary.csv`：`source,zh-TW,en,ja,...`
- ASR 端：作為 hotwords / Whisper `initial_prompt` / Azure phrase list。
- MT 端：LLM 類引擎注入 prompt；DeepL 用官方 glossary；其他引擎做翻譯後的字串替換。
- LLM 翻譯 prompt 帶入前 2 句 final 當上下文，要求只輸出譯文、保持口語、不加解釋。

## 3. 句段模型與延遲策略

```python
Segment:
  id: int            # 單調遞增
  rev: int           # 每次更新 +1
  status: "partial" | "final"
  src_text: str      # 只存紀錄、給觀眾頁「顯示原文」選項用；投影不顯示
  tr: dict[lang, str]
  t_start, t_end: float
  engine: str
```
- **partial 譯文**：`partial_translate` = `off | throttled`（預設 throttled，最多每 `partial_tr_interval_ms`＝700ms 翻一次）。e2e 引擎的中間譯文直接使用。
- final 送出後，覆蓋同 id 的 partial 譯文。
- overlay 上 partial 以 `partial_opacity`（預設 0.75）顯示，final 為不透明，讓觀眾看得出哪些字還會變動。
- 延遲目標（說完一句到 final 譯文出現）：雲端 ≤ 1.5s；離線（有 GPU）≤ 3s；CPU 模式盡力而為，控制台即時顯示延遲數值。

## 4. Overlay（投影字幕層）

### 4.1 視窗行為
- 每個 overlay 綁定一個顯示器（控制台列出所有螢幕的名稱和解析度，預設選非主螢幕＝投影機）。
- 透明、無邊框、不出現在工作列、不搶焦點、滑鼠點擊穿透。
- Windows：`setAlwaysOnTop(true,'screen-saver')`，並每 2 秒重新確認置頂（PowerPoint 放映開始時可能搶到最上層）。
- macOS：`type:'panel'` + `visibleOnFullScreen`，要能蓋在 Keynote / PowerPoint / 預覽程式的全螢幕 Space 上（M4 驗證）。
- **已知限制**：使用「獨佔全螢幕（exclusive fullscreen）」的少數播放器和遊戲蓋不過去。控制台的說明頁要寫明這點，並建議改用無邊框全螢幕或 PowerPoint 內嵌影片播放。

### 4.2 外觀設定（每個 profile）
| 群組 | 欄位 |
|---|---|
| 位置 | 錨點（上中／下中／左下…九宮格）、X/Y 偏移（螢幕 %）、字幕框寬度（%） |
| 文字 | 字體（列出系統字體＋可載入自訂字體檔）、大小（px，以該螢幕解析度為準）、粗細、顏色、行高、對齊、最多行數（1–3） |
| 可讀性 | 描邊顏色和寬度、陰影、底框顏色／透明度／內距／圓角 |
| 行為 | 靜音多久後淡出（預設 4s）、partial 透明度、換行策略（中日文依字元，英文依單字） |

- **位置編輯模式**：快捷鍵切換，暫時關閉點擊穿透，可以直接拖曳字幕框、拉寬度，顯示格線和安全區框線；再按一次儲存並恢復穿透。
- 控制台有即時預覽：用假字幕（三種語言各一句範例）驗證字體和換行。
- 設定檔可複製、匯出、匯入（JSON），例如「大會堂投影」「小教室電視」兩組。

### 4.3 全域快捷鍵（可在控制台改）
| 預設 | 功能 |
|---|---|
| Ctrl+Alt+S | 顯示／隱藏字幕 |
| Ctrl+Alt+P | 暫停／繼續辨識（Q&A 或播影片時用） |
| Ctrl+Alt+L | 循環切換投影語言 |
| Ctrl+Alt+C | 清除畫面上的字幕 |
| Ctrl+Alt+E | 位置編輯模式 |
| Ctrl+Alt+↑/↓ | 字體放大／縮小 |
| Ctrl+Alt+Q | 在投影畫面角落顯示／隱藏觀眾頁 QR Code |

macOS 對應改用 Cmd+Option。

## 5. 控制台（/control）
- 開講前：選麥克風（含音量表）、講者語言、投影語言、引擎模式（離線／雲端＋離線待命）、profile、術語表。
- **檢查鈕**：依序跑「麥克風 → 離線模型載入 → 雲端金鑰驗證 → 測試句延遲」，每項顯示 ✅／❌。
- 講中：大型「暫停」按鈕、目前引擎狀態、延遲、最近 5 句原文＋譯文（只有講者看得到，可以即時發現辨識錯誤）、觀眾人數與各語言人數。
- **手動修正**（M3）：點最近一句的譯文可以直接改字，改完重新推送到 overlay 和觀眾頁。
- 引擎金鑰存在 OS keychain（`keyring` 套件），不寫入設定檔或 repo。

## 6. 觀眾頁（/a/<session>）
- 手機網頁，不需安裝 App；首次進入選語言（瀏覽器語言預先選好），可隨時切換；可勾選「同時顯示原文」。
- 顯示捲動字幕列表，最新一句在底部，字體大小可調，深色模式。
- 只要有任何一位觀眾選了某個語言，core 就把該語言加入 fan-out；設定 `max_audience_langs`（預設 5）上限，避免雲端費用暴增。
- 中途加入的觀眾可以看到本場最近 50 句。
- **網路模式**
  - M3 區網模式：core 監聽 `0.0.0.0:<port>`，QR 內容是 `http://<筆電區網IP>:<port>/a/<session>`。會場 Wi-Fi 常開啟裝置隔離，所以說明文件要建議使用旅行路由器或筆電熱點。
  - M4 中繼模式：core 用 WebSocket＋token 把句段推到雲端 relay（FastAPI，可放在既有 Linode），觀眾連 relay 的短網址；觀眾的語言選擇再回傳給 core。
- 觀眾頁只能讀取，沒有任何寫入或控制 API。

## 7. 紀錄與匯出
- SQLite `data/sessions.db`：`sessions`、`segment_revisions`（append-only，每個 rev 一列）、`engine_events`（切換、錯誤、fallback）、`latency_samples`。
- 原始音訊錄音預設關閉，可開啟（存成 `data/audio/<session>.flac`，方便事後重新辨識）。
- 講完可以匯出每個語言的 SRT / TXT（有錄音時 SRT 時間碼才有意義）。

## 8. 設定與資料位置
- `config/default.json`（隨程式發布）＋使用者設定（Win `%APPDATA%/LiveSubtitleOverlay/`，Mac `~/Library/Application Support/LiveSubtitleOverlay/`）。
- 離線模型放在使用者資料夾 `models/`；提供「下載離線模型」按鈕和 CLI `python -m core.tools.fetch_models`，**到會場前先下載好**。

## 9. 打包
- Windows：electron-builder（NSIS 安裝檔）；core 用 PyInstaller onedir 放進 `resources/core/`。CUDA 版和 CPU 版分成兩個安裝檔，或首次啟動時偵測後下載 CUDA 相依套件（M1 先做開發模式即可，打包放 M2 結尾）。
- macOS（M4）：faster-whisper 在 Mac 只能跑 CPU，Apple Silicon 改用 `mlx-whisper` adapter；需要麥克風權限、簽章、公證。

## 10. 里程碑

| 階段 | 內容 | 驗收 |
|---|---|---|
| **M1 Windows 離線核心** | core 骨架＋WS 協定、faster-whisper＋Ollama 串接管線、overlay 視窗（穿透＋置頂＋選螢幕）、外觀設定與位置編輯、快捷鍵、控制台基本版、SQLite 紀錄 | 在 PowerPoint 放映和 Acrobat 全螢幕上看得到字幕且滑鼠可以正常操作簡報；中文講者→英文字幕 final 延遲 ≤ 3s（GPU） |
| **M2 雲端與穩定性** | Azure Speech Translation、OpenAI、DeepL adapter；自動 fallback；術語表；檢查鈕；Windows 打包 | 拔網路線時 5 秒內自動切換到離線，字幕不中斷超過 5 秒 |
| **M3 觀眾頁** | 區網觀眾頁＋QR、多語 fan-out、手動修正譯文、SRT 匯出 | 3 支手機分別選 en / ja / zh-TW，同時收到字幕 |
| **M4 中繼與 Mac** | relay server、mlx-whisper、macOS overlay 與打包 | Mac 上蓋得過 Keynote 全螢幕；手機透過 4G 用短網址收到字幕 |

### 目前狀態（2026-12-11）
- **M1 進行中**。第 1 步完成：WS 協定（`docs/protocol.md`）、Segment 模型、Mock 引擎、pipeline 狀態機、SQLite 紀錄、overlay／控制台、Electron 外殼（穿透、置頂、選螢幕、快捷鍵、系統匣）。
- 第 2 步完成：麥克風擷取（含音量表、選擇裝置）、Silero VAD、faster-whisper 串流（LocalAgreement）、Ollama、DeepL、硬體偵測與自動模式、混合模式、`fetch_models`、測試錄音（zh／en，由 Windows TTS 產生，日文待補真人錄音）。
- 下一步：M1 收尾（實機驗收、延遲量測、控制台快捷鍵編輯），之後進 M2。
- 實機驗收（PowerPoint／Acrobat 全螢幕）尚未進行，清單見 `PROGRESS.md`。
- 提前完成 M4 的 Mac 部分（2026-12-12，從原始碼執行，尚未打包）：macOS overlay（`type:'panel'`＋accessory，已在 Chrome／Safari／Keynote 全螢幕驗證）、mlx-whisper adapter（M3 Max：說完到中文 final 0.83s、到英文譯文約 1.4s）、macOS 麥克風權限提示。Mac 打包、簽章、公證仍在 M4。
- 提前完成 M2 的打包項目：Windows 安裝檔（`packaging/build.ps1`），GPU 元件與模型改由控制台按需下載；繁中使用說明與測試指南在 `docs/`。

## 11. 測試
- `tests/fixtures/`：中文、英文、日文各一段 1–2 分鐘講稿錄音（含專有名詞），以及對應的參考文字。
- 用 `--audio-file` 參數把錄音當成麥克風輸入，讓 pipeline 可以在沒有麥克風的環境下跑完整流程。
- `MockASR` / `MockMT` adapter：給 UI、overlay 和 WS 協定測試使用，不需要模型。
- 自動化：pytest 測 pipeline 狀態機（partial→final、rev 遞增、fan-out、fallback 觸發）；Playwright 測 control / audience 頁面。
- 手動驗收清單（實機）：PowerPoint 放映（單螢幕／簡報者檢視模式＋投影機）、Acrobat 全螢幕、Edge 全螢幕 PDF、VLC／電影與電視全螢幕影片、Windows 縮放 100%／150% 雙螢幕的位置是否正確。

## 12. 待確認（不影響 M1 開工）
- 簡報筆電的 GPU 等級（決定離線預設模型大小；沒有 NVIDIA GPU 時可能要讓 ASR 跑在區網內另一台機器上，列為 M4 之後的選項）。
- 雲端主力用 Azure 還是 OpenAI（兩個都先做 adapter，實測中文→英日的品質和延遲後再決定預設值）。
