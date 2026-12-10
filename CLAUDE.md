# CLAUDE.md — Live Subtitle Overlay

完整需求在 SPEC.md，開工前先讀。本檔是工作守則。

## 專案一句話
講者語音 → 辨識 → 翻譯 → 透明點擊穿透字幕層，蓋在任何全螢幕簡報上；另提供手機觀眾頁。Windows 優先，macOS 之後做。

## 目錄結構（目標）
```
core/                 Python 3.12 + FastAPI
  main.py             啟動 uvicorn、載入設定
  audio/              麥克風擷取、檔案輸入（--audio-file）
  vad/                silero-vad
  engines/
    base.py           ASREngine / MTEngine / E2EEngine Protocol
    registry.py
    asr/  mt/  e2e/   各 adapter，一個檔案一個引擎
    mock.py           MockASR / MockMT
  pipeline/           句段狀態機、fan-out、fallback
  hub/                WebSocket：/ws/overlay /ws/control /ws/audience
  store/              SQLite（append-only）
  web/                overlay.html control.html audience.html + 共用 subtitle 元件
  tools/fetch_models.py
shell/                Electron（overlay 視窗、控制台視窗、系統匣、快捷鍵、啟動 core）
config/default.json
tests/  fixtures/
```

## 開發順序
1. 先定 WebSocket 訊息格式（`core/hub/protocol.py` + `docs/protocol.md`）和 Segment 模型，用 MockASR/MockMT 跑通 overlay 和控制台。
2. 再接 faster-whisper + Ollama。
3. 最後才接雲端引擎。每個里程碑結束都要更新 SPEC.md 的狀態。

## 常用指令
```bash
uv sync                                         # 安裝 Python 相依
uv run python -m core.main --mock               # 用假引擎啟動
uv run python -m core.main --audio-file tests/fixtures/zh_talk.wav
uv run pytest
cd shell && npm install && npm run dev          # 啟動 Electron（會自動啟動 core）
```

## 規則
- **UI 文字一律台灣繁體中文**；程式碼、識別名稱、commit 訊息用英文。
- 引擎相關邏輯只能放在 adapter 裡，pipeline 不可以出現任何特定廠商的程式碼。
- API 金鑰只存在 OS keychain（keyring），不要寫進設定檔、log 或測試；`.env` 加入 .gitignore。
- SQLite 紀錄只新增不覆寫（segment 每次修改都新增一個 rev）。
- 所有可調參數放在 config，現場調整不改程式碼。
- 沒有麥克風的環境用 `--audio-file` 測試，不要因為沒有麥克風就跳過 pipeline 測試。
- Overlay 視窗不可以搶焦點：不可以呼叫 `focus()`，建立時 `focusable:false`、`skipTaskbar:true`。
- 改 overlay 視窗行為後，要在 PROGRESS 或 PR 描述列出需要在實機（PowerPoint 放映、Acrobat 全螢幕）手動驗證的項目，雲端環境驗證不了的事不要宣稱已完成。
- 雲端 adapter 要有逾時和重試上限，失敗時丟出統一的 `EngineError`，讓 pipeline 決定是否 fallback。
- Git 使用既有的 Otaru-NTHU 身分提交。
