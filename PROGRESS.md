# PROGRESS

## 2026-12-12 — macOS (Apple Silicon) from source: overlay over fullscreen Spaces + mlx-whisper (M4 pulled forward)（完成）

Done:
- `shell/main.js` (macOS only): overlay is a non-activating `type:'panel'`; app runs with activation policy
  `accessory` (menu-bar icon, no Dock icon) so `setVisibleOnAllWorkspaces(true, {visibleOnFullScreen:true})`
  sticks on other apps' fullscreen Spaces; re-asserted every 2 s with `skipTransformProcessType` (no Dock flicker).
  `--dock` keeps a regular Dock app for debugging. Control window is activated with `app.focus({steal:true})`.
  Startup log prints `allWorkspaces=true alwaysOnTop=true`.
- `core/engines/asr/mlx_whisper.py`: mlx-whisper adapter on the same `VadChunkedASR` / LocalAgreement wrapper;
  every MLX call on one dedicated thread. Shared Whisper text helpers moved to `asr/whisper_text.py`.
- `apple_silicon` preset → `mlx_whisper` large-v3-turbo (+ qwen3:8b with ≥24 GB RAM). `engines.offline.asr` /
  `engines.hybrid.asr` are now `"auto"` = the preset's local ASR; an explicit name still wins.
  Control panel 「模型與元件」 and `fetch_models` download the mlx model on Apple Silicon.
- `mlx-whisper` added to the `local` extra (darwin/arm64 only; pulls torch, ≈1 GB).
- Microphone on macOS: device list via Core Audio. A denied permission gives digital silence instead of an
  error, so 2 s of exact zeros now shows a 「系統設定 › 隱私權與安全性 › 麥克風」 hint in the control panel.
- `core/tools/bench_asr.py`: real-time fixture benchmark (latency, CER, optional MT).
- Setup on this Mac: Homebrew prefix is not writable by this user, so uv (astral installer) and Node 26 LTS
  (nodejs.org tarball, SHA-256 checked) live in `~/.local`. Run from Terminal with `export PATH=~/.local/bin:$PATH`.
- Tests: 53 pass (incl. real faster-whisper and mlx-whisper on zh/en fixtures).

Measured on this machine (MacBook Pro M3 Max, 96 GB, `zh_talk.wav` fed in real time, 7 sentences):

| | mlx large-v3-turbo (GPU) | faster-whisper small CPU int8 (old preset) | faster-whisper turbo CPU int8 |
|---|---|---|---|
| speech end → zh final (incl. 500 ms silence) | **0.83 s** | 1.72 s | 7.95 s |
| decode per pass | 0.36 s | 0.94 s | 4.56 s |
| first partial | 1.0 s | 1.6 s | 5.2 s |
| CER | 0.6 % (講者→講著) | 0.0 % | 1.2 % |
| load (cached) | 2.4–3.9 s | 1.6 s | 5.8 s |

- With Ollama qwen3:8b (zh→en): MT 0.56 s per sentence; speech end → final English ≈ 1.4 s (SPEC offline target ≤ 3 s).
- The fixture is clean TTS, so it cannot separate small vs turbo accuracy; judge on a real voice.

Verified by hand on this Mac (2026-12-12):
- [x] Overlay above Chrome fullscreen, Safari fullscreen and Keynote playback; clicks and arrow keys still reach
      the presentation; subtitles stay when swiping between Spaces.
- [x] Launched from Terminal.app: macOS asked for microphone access for 終端機; Core Audio device list, level meter
      and live zh→en subtitles worked.

### 需要在實機手動驗證（本步新增）
- [ ] 會場投影機／第二螢幕：字幕出現在投影機那一路、位置與字級正確（Retina 縮放 + 外接螢幕）。
- [ ] Keynote 簡報者顯示器模式（講者畫面在筆電、投影片在投影機）。
- [ ] PowerPoint for Mac 放映、預覽程式（Preview）全螢幕 PDF。
- [ ] 快捷鍵 Cmd+Option+S/P/L/C/E 在全螢幕簡報中可用，且不搶走簡報的鍵盤焦點。
- [ ] 位置編輯模式（Cmd+Option+E）在全螢幕 Space 上可以拖曳，結束後恢復穿透。
- [ ] 會場實際收音（現場麥克風／講者音量）下的辨識率與延遲；長時間（1 小時）執行的溫度與記憶體。
- [ ] 冷開機後第一次啟動：mlx 模型與 Ollama 載入時間、第一句不逾時。

## 2026-12-11 — Windows installer + zh-TW docs (pulled forward from M2)（完成）

Done:
- `packaging/build.ps1`: PyInstaller one-dir core (`lso-core.exe`, ~265 MB) + electron-builder NSIS installer
  (`shell/dist/LiveSubtitle-Setup-<ver>.exe`, ~192 MB, per-user, no admin). Shell runs `resources/core/lso-core.exe`
  when packaged, `uv run` otherwise.
- CUDA/cuDNN are not bundled (≈1.8 GB). `core/assets.py` downloads the official NVIDIA wheels from PyPI
  (pinned versions, sha256 checked), extracts only the DLLs into `%APPDATA%/LiveSubtitleOverlay/cuda`;
  `hw.detect` / faster-whisper look there too. After the download the runtime re-detects hardware and reloads engines.
- Control panel 「模型與元件」: GPU runtime / Whisper / Ollama model with download buttons and progress;
  Ollama not installed → link to ollama.com; installed but not running → hint + re-check.
- Control panel DeepL key field → OS keychain via `set_api_key` (never echoed; validation errors no longer
  include input values). State exposes only `api_keys: {deepl: bool}`.
- Docs: `README.md`, `docs/使用說明.md` (colleague install & usage), `docs/測試指南.md` (test layers A–D).
- Verified on this machine: silent install → app starts bundled core → GPU download (1.2 GB, 46 s) → engines reload on
  CUDA → translations at ~0.2 s; quitting kills the core; uninstall removes shortcuts, keeps user data. 46 tests pass.

Not verified:
- Installer on a clean PC without a dev environment (no VC++ runtime / no NVIDIA) — see 測試指南 D5.
- SmartScreen behavior for the unsigned installer on other PCs.

### 需要在實機手動驗證（本步新增）
- [ ] 同事電腦（無開發環境）安裝並完成元件下載、成功出字幕。
- [ ] 無 NVIDIA 顯卡電腦：「GPU 加速元件」顯示「不需要」，自動模式選擇正確。

## 2026-12-11 — M1 step 2: real engines + hardware presets + hybrid mode（完成）

Done:
- `core/hw.py` hardware detection; `core/engines/presets.py` tiers (nvidia_high / nvidia_mid /
  nvidia_low / apple_silicon / cpu) fill `"auto"` engine options and pipeline settings.
- Engine modes `auto` / `offline` / `hybrid` / `cloud` (`core/engines/setup.py`): unavailable modes fall
  back toward offline with a reason; live switching from the control panel (segment ids continue).
- Silero VAD on onnxruntime (model bundled with faster-whisper, no torch); generic streaming wrapper
  (`engines/asr/streaming.py`: VAD regions, 0.8 s re-decode partials, LocalAgreement, final on 500 ms
  silence or 12 s); faster-whisper adapter (CUDA DLLs from pip, Traditional-Chinese prompt, full-width
  punctuation); Ollama adapter (think off, context + glossary in prompt, warm-up); DeepL adapter
  (keyring key, free/pro endpoint, context). Shared HTTP timeout/retry → `EngineError`.
- Microphone capture (sounddevice, MME on Windows, resampled to 16 kHz), device picker, level meter,
  mic error shown in the control panel.
- `core.tools.fetch_models` (preset-chosen Whisper + Ollama models), `core.tools.set_key`.
- Fixtures `tests/fixtures/zh_talk.wav` / `en_talk.wav` (Windows TTS) + reference text.
- Tests: 45 (incl. real Whisper on both fixtures; skipped when the model isn't downloaded).

Measured on this machine (RTX 4080 16 GB, auto → offline, turbo float16 + qwen3:8b, zh_talk.wav real time):
- Engines ready in 2.5 s when models are cached (first ever load after download: ~60 s).
- Final translation 0.11–0.25 s after the Chinese final; all 7 sentences correct, Traditional characters.
- The very first run right after `ollama pull` timed out on the first sentences (cold load); warm-up now
  loads Whisper first and runs a real-sized translation before audio starts. Re-check on a cold boot.

Not done yet:
- Japanese fixture (no Japanese TTS voice on this machine; needs a real recording).
- Latency "說完一句到 final 譯文" end-to-end measurement with a live mic (current number excludes VAD's 500 ms silence wait and ASR decode).
- DeepL glossary (server-side) — now post-replacement; hotkey editing UI; Playwright tests.

### 需要在實機手動驗證（本步新增）
- [ ] 用真的麥克風講中文：字幕延遲、未定稿文字閃動程度是否可接受。
- [ ] 沒有 NVIDIA 的筆電：自動模式選到「混合」或（無 DeepL 金鑰時）「離線」小模型，控制台說明正確。
- [ ] 開機後第一次啟動（冷啟動）：第一句不逾時。

## 2026-12-11 — M1 step 1: protocol + Segment model + mock engines（完成）

Done:
- `core/`: FastAPI core, config (defaults + `%APPDATA%/LiveSubtitleOverlay/config.json`), Segment model,
  engine Protocols + registry, MockASR/MockMT, pipeline state machine (partial→final, rev, throttled
  partial translation, stale-result drop, context, fan-out, MT failure events), WS hub with
  `/ws/overlay` `/ws/control` `/ws/audience` (control/overlay loopback-only), append-only SQLite store,
  `--audio-file` WAV input (any rate/channels → 16 kHz mono).
- `core/web/`: overlay (anchor/offset/width, 1–3 line clamp, partial opacity, fade, edit mode with drag
  + width handles, grid and safe area), control panel (pause, show/hide, clear, edit mode, projection
  language, display picker, last 5 segments, appearance form with live preview, profiles
  duplicate/export/import, hotkey list, engine events). UI text is Traditional Chinese (Taiwan).
- `shell/`: Electron overlay window (transparent, `focusable:false`, `skipTaskbar:true`, click-through,
  `screen-saver` level re-asserted every 2 s, `showInactive`, zoom 1/scaleFactor), control window,
  tray, global shortcuts, core supervision (restart up to 5×/min; core exits if the shell dies).
- Tests: 19 pytest (pipeline state machine, hub/protocol through FastAPI, store, audio).
- Checked on this machine (single 3440×1440 monitor): Electron + mock core starts, control panel live,
  overlay renders, edit-mode drag saves the position.

Not done yet (next steps):
- M1 step 2: microphone capture (sounddevice), silero-vad, faster-whisper adapter (LocalAgreement
  partials), Ollama MT adapter, `core/tools/fetch_models.py`, `tests/fixtures/` recordings.
- Playwright tests for the control page.
- Hotkey editing in the control panel (now: edit `hotkeys` in the user config.json).

### 需要在實機手動驗證（雲端／本機自動測試驗證不了）
- [ ] PowerPoint 放映（單螢幕）時字幕在最上層，滑鼠點擊可以正常換頁（點擊穿透）。
- [ ] PowerPoint 簡報者檢視＋投影機：字幕出現在投影機那一路，簡報者畫面不受影響。
- [ ] 放映開始後幾秒內字幕仍在最上層（2 秒重新置頂）。
- [ ] Acrobat 全螢幕、Edge 全螢幕 PDF、VLC／電影與電視全螢幕影片。
- [ ] 字幕層出現時不搶焦點：按快捷鍵、切換語言時簡報仍保有鍵盤焦點（方向鍵可換頁）。
- [ ] 位置編輯模式（Ctrl+Alt+E）：可以拖曳、拉寬度；結束後恢復點擊穿透。
- [ ] Windows 縮放 100%／150% 雙螢幕：字幕位置與字級（px 以投影機解析度計）正確；控制台預覽比例一致。
- [ ] 熱插拔投影機：字幕層移到正確螢幕。
