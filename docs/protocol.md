# WebSocket protocol (v1)

Source of truth: `core/hub/protocol.py`. Every message is a JSON object with a
`type` field. Bump `PROTOCOL_VERSION` on incompatible changes.

| Endpoint | Who | Access |
|---|---|---|
| `/ws/overlay` | projection overlay (Electron), control-panel preview | loopback only |
| `/ws/control` | control panel, Electron shell (hotkeys, displays) | loopback only |
| `/ws/audience` | audience phones (M3) | any host, read-only |

Non-loopback connections to `/ws/overlay` and `/ws/control` are closed with code 4403.

## Server → client

| type | sent to | payload |
|---|---|---|
| `hello` | all, on connect | `v`, `role`, `session_id` |
| `state` | overlay, control | `state`: paused, visible, edit_mode, source/projection lang, target_langs (selectable), languages, `mode` (effective), `requested_mode` (incl. `auto`), `modes[]` (`id, available, reason`), `mode_note`, asr/mt engine, `engine_status` (`loading`/`ready`/`error`), `engine_detail`, `hardware` (`summary, tier, tier_label, recommended_mode, note, detail`), `audio_source` (`mic`/`file`/`mock`), `mic_devices[]`, `audio_device`, fallback_active, last_latency_ms, audience_counts, displays, display_id, profile(s), hotkeys |
| `style` | overlay, control | `profile`, `style` (schema: `core/style.py`) |
| `snapshot` | all, on connect and when the view must be replaced | overlay: `lines[]`; control: `segments[]`; audience: `lines[]` |
| `segment` | all, on every segment rev | overlay: `line`; control: `segment`; audience: `line` |
| `engine_event` | control | `kind` (`engine_ready`, `engine_error`, `mt_error`, `asr_error`, `audio_error`, `pause`, `resume`, `config`), `engine`, `detail`, `ts` |
| `audio_level` | control, ~10/s | `dbfs` (microphone level), `speech` |
| `error` | the sender of a bad command | `message` |

Views of a segment:

- **control** gets the full `Segment`: `id, rev, status, src_text, tr{lang: text}, t_start, t_end, engine`.
- **overlay** gets `OverlayLine`: `id, rev, status, lang, text`. Translation only, never the source text.
- **audience** gets `AudienceLine`: `OverlayLine` + `src_text` (for the optional "show original" view).

A client keeps the newest `rev` per `id`. `status: "final"` text is opaque; `"partial"` is drawn at `partial_opacity`.

## Client → server

Control (`/ws/control`):

| type | fields |
|---|---|
| `set_paused` / `toggle_paused` | `paused` |
| `set_visible` / `toggle_visible` | `visible` |
| `set_projection_lang` | `lang` |
| `cycle_lang` | — |
| `set_source_lang` | `lang` (saved; applies on next core start) |
| `clear` | — clears the projection only |
| `set_edit_mode` / `toggle_edit_mode` | `on` (leaving edit mode saves the style) |
| `font_step` | `delta` (±1 × `font_step_px`, saved) |
| `update_style` | `patch` (deep-merged into the active profile, validated, not saved) |
| `save_style` | — |
| `select_profile` / `duplicate_profile` / `import_profile` | `profile` / `name` / `name, style` |
| `shell_displays` | `displays[]` (`id, label, width, height, scale_factor, primary`), sent by Electron |
| `select_display` | `display_id` |
| `set_mode` | `mode`: `auto` / `offline` / `hybrid` / `cloud` (saved; engines reload live) |
| `select_mic` | `device` (name, or `null` for the system default; saved) |
| `refresh_devices` | — re-list microphones |

Overlay (`/ws/overlay`): only `update_style` with a `position` patch, and only in edit mode.

Audience (`/ws/audience`): only `set_lang` `{lang}`. A language chosen by any audience member joins the
translation fan-out (capped by `pipeline.max_audience_langs`); the reply is a `snapshot` of recent lines.

## REST

`GET /api/health`, `GET /api/state`, `GET /api/engines`, `GET /api/profiles/{name}` (export).
