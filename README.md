# 即時字幕 Live Subtitle Overlay

講者說話 → 即時語音辨識 → 翻譯 → 字幕直接蓋在投影畫面上。

- 字幕是**透明、滑鼠點得穿**的一層，蓋在 PowerPoint 放映、Acrobat 全螢幕、瀏覽器等任何全螢幕畫面上，不會搶走簡報的焦點。
- 講者另有一個**控制台**：暫停、切換投影語言、調整字幕外觀，以及看最近 5 句原文和譯文。
- 預設**完全離線**：有 NVIDIA 顯卡的電腦，辨識和翻譯都在本機做，不用網路，也不會把講話內容送到雲端。
- 目前支援 **Windows 10／11（64 位元）**。macOS 版還在規劃中。

---

## 下載安裝（給一般使用者）

1. 到 [Releases 頁面](https://github.com/Otaru-NTHU/live-subtitle-overlay/releases/latest) 下載 `LiveSubtitle-Setup-x.y.z.exe`（約 190 MB）。
2. 執行安裝檔。安裝檔沒有數位簽章，所以 Windows 可能會跳出藍色的「Windows 已保護您的電腦」：
   點 **其他資訊** → **仍要執行**。
3. 照畫面安裝（不需要系統管理員權限），桌面會出現「即時字幕」捷徑。
4. 第一次開啟後，到控制台的「引擎與硬體」卡片，照提示下載需要的模型與元件。

**詳細步驟、建議設定和常見問題請看 → [使用說明](docs/使用說明.md)**

### 電腦需求

| 你的電腦 | 會怎麼運作 | 建議 |
|---|---|---|
| NVIDIA 顯卡 10 GB 以上（例：RTX 3080／4070 Ti 以上） | 全部離線，品質最好 | 下載「GPU 加速元件」＋安裝 Ollama |
| NVIDIA 顯卡 6–10 GB（例：RTX 3060／4060） | 全部離線，用比較小的模型 | 同上 |
| NVIDIA 顯卡 6 GB 以下 | 辨識在本機，翻譯用雲端 DeepL | 申請 DeepL 金鑰（有免費方案） |
| 沒有 NVIDIA 顯卡（一般筆電、內顯） | 辨識用 CPU 小模型，翻譯用雲端 DeepL | 申請 DeepL 金鑰 |

程式會自動偵測硬體並選好預設，控制台裡也可以手動切換模式。

- 硬碟空間：程式約 500 MB；模型另外 1–8 GB，依電腦而定。
- 麥克風：任何 Windows 認得的麥克風都可以，建議用領夾式或手持無線麥克風。

---

## 講中快速鍵

| 快速鍵 | 功能 |
|---|---|
| `Ctrl` + `Alt` + `S` | 顯示／隱藏字幕 |
| `Ctrl` + `Alt` + `P` | 暫停／繼續辨識 |
| `Ctrl` + `Alt` + `L` | 切換投影語言（中→英→日） |
| `Ctrl` + `Alt` + `C` | 清除畫面上的字幕 |
| `Ctrl` + `Alt` + `E` | 位置編輯模式（用滑鼠拖曳字幕位置） |
| `Ctrl` + `Alt` + `↑`／`↓` | 字放大／縮小 |

系統匣（右下角）的圖示按右鍵，也可以開啟控制台或結束程式。

---

## 隱私

- 離線模式下，聲音和文字都不會離開這台電腦。
- 混合模式只會把**辨識出的文字**送到 DeepL 翻譯，不會送出聲音。
- DeepL 金鑰存在 Windows 認證管理員裡，不會寫進任何設定檔。
- 設定和模型存在 `%APPDATA%\LiveSubtitleOverlay`。解除安裝時這個資料夾會保留，要完全移除請手動刪除它。

---

## 給開發者

需要 [uv](https://docs.astral.sh/uv/) 和 Node.js 20 以上。

```powershell
uv sync --extra local --extra cuda      # Python 相依（cuda 是 NVIDIA 顯卡用的）
uv run python -m core.main --mock       # 用假引擎啟動，瀏覽器開 http://127.0.0.1:8765/control
uv run pytest                           # 測試
cd shell; npm install; npm run dev      # 啟動 Electron（會自動啟動 core）
```

打包安裝檔：

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

產出 `shell\dist\LiveSubtitle-Setup-<版本>.exe`。GPU 元件（約 1 GB）不包在安裝檔裡，使用者在控制台按下載時，才從 PyPI 上 NVIDIA 官方的套件取得。

- 需求與架構：[SPEC.md](SPEC.md)
- WebSocket 協定：[docs/protocol.md](docs/protocol.md)
- 開發進度：[PROGRESS.md](PROGRESS.md)
- 測試方法：[docs/測試指南.md](docs/測試指南.md)
