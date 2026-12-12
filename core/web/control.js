import { connect } from "/static/shared/subtitle.js";

const $ = (id) => document.getElementById(id);
let state = null, style = null;
const segments = new Map();
const events = [];
let previewLang = null;

const HOTKEY_LABELS = {
  toggle_visible: "顯示／隱藏字幕",
  toggle_pause: "暫停／繼續辨識",
  cycle_lang: "循環切換投影語言",
  clear: "清除畫面字幕",
  toggle_edit: "位置編輯模式",
  font_up: "字體放大",
  font_down: "字體縮小",
};
const EVENT_LABELS = {
  pause: "已暫停辨識", resume: "繼續辨識", mt_error: "翻譯失敗", asr_error: "辨識失敗",
  audio_error: "音訊錯誤", config: "設定變更", fallback: "切換到離線引擎",
  engine_ready: "引擎就緒", engine_error: "引擎錯誤",
};
const MODE_LABELS = { auto: "自動", offline: "離線", hybrid: "混合", cloud: "雲端", mock: "模擬引擎" };
const MODE_HINTS = {
  auto: "依硬體自動選擇",
  offline: "辨識、翻譯都在這台電腦",
  hybrid: "本機辨識＋雲端翻譯",
  cloud: "辨識、翻譯都用雲端",
};
const ANCHORS = [
  ["top-left", "左上"], ["top-center", "上中"], ["top-right", "右上"],
  ["middle-left", "左中"], ["middle-center", "正中"], ["middle-right", "右中"],
  ["bottom-left", "左下"], ["bottom-center", "下中"], ["bottom-right", "右下"],
];
const FONTS = ["Microsoft JhengHei", "Microsoft YaHei", "Yu Gothic", "Meiryo", "Noto Sans TC", "Noto Sans JP", "Segoe UI", "Arial", "PMingLiU"];

// [group, key, label, kind, extra]
const FIELDS = [
  ["position", "anchor", "錨點", "select", ANCHORS],
  ["position", "offset_x_pct", "X 偏移（%）", "number", { step: 0.5, min: -100, max: 100 }],
  ["position", "offset_y_pct", "Y 偏移（%）", "number", { step: 0.5, min: -100, max: 100 }],
  ["position", "width_pct", "寬度（%）", "number", { step: 1, min: 10, max: 100 }],
  ["text", "font_family", "字體", "font"],
  ["text", "font_size_px", "大小（px）", "number", { step: 2, min: 12, max: 240 }],
  ["text", "font_weight", "粗細", "select", [[400, "一般"], [500, "中等"], [700, "粗體"], [900, "特粗"]]],
  ["text", "color", "文字顏色", "color"],
  ["text", "line_height", "行高", "number", { step: 0.05, min: 0.8, max: 3 }],
  ["text", "align", "對齊", "select", [["left", "靠左"], ["center", "置中"], ["right", "靠右"]]],
  ["text", "max_lines", "最多行數", "select", [[1, "1 行"], [2, "2 行"], [3, "3 行"]]],
  ["readability", "stroke_color", "描邊顏色", "color"],
  ["readability", "stroke_width_px", "描邊寬度（px）", "number", { step: 0.5, min: 0, max: 20 }],
  ["readability", "shadow", "陰影（CSS）", "text"],
  ["readability", "box_color", "底框顏色", "color"],
  ["readability", "box_opacity", "底框不透明度", "number", { step: 0.05, min: 0, max: 1 }],
  ["readability", "box_padding_px", "底框內距（px）", "number", { step: 1, min: 0, max: 100 }],
  ["readability", "box_radius_px", "底框圓角（px）", "number", { step: 1, min: 0, max: 100 }],
  ["behavior", "fade_after_s", "靜音幾秒後淡出（0＝不淡出）", "number", { step: 0.5, min: 0, max: 120 }],
  ["behavior", "partial_opacity", "未定稿文字透明度", "number", { step: 0.05, min: 0.1, max: 1 }],
  ["behavior", "wrap", "換行策略", "select", [["auto", "自動（中日依字元、英文依單字）"], ["char", "依字元"], ["word", "依單字"]]],
];
const GROUPS = { position: "位置", text: "文字", readability: "可讀性", behavior: "行為" };

const ws = connect("/ws/control", {
  onStatus(ok) {
    $("conn").textContent = ok ? "已連線" : "連線中斷，重新連線中…";
    $("conn").className = `chip ${ok ? "ok" : "bad"}`;
  },
  onMessage(msg) {
    switch (msg.type) {
      case "state": state = msg.state; renderState(); break;
      case "style": style = msg.style; fillForm(); break;
      case "snapshot": segments.clear(); msg.segments.forEach((s) => segments.set(s.id, s)); renderRecent(); break;
      case "segment": segments.set(msg.segment.id, msg.segment); renderRecent(); break;
      case "engine_event": events.unshift(msg); events.length = Math.min(events.length, 30); renderEvents(); break;
      case "audio_level": renderLevel(msg.dbfs); break;
      case "error": $("save-note").textContent = `錯誤：${msg.message}`; break;
    }
  },
});
const send = (obj) => ws.send(obj);

// ------------------------------------------------------------- state --
function langName(code) { return state?.languages[code] || code; }

function langButtons(container, current, onPick) {
  container.replaceChildren(...state.target_langs.map((code) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = langName(code);
    b.classList.toggle("on", code === current);
    b.onclick = () => onPick(code);
    return b;
  }));
}

function renderState() {
  const s = state;
  const modeName = MODE_LABELS[s.mode] || s.mode;
  const statusName = { loading: "載入中", ready: "就緒", error: "錯誤" }[s.engine_status];
  $("engine").textContent = `${modeName}模式・${statusName}`;
  $("engine").className = `chip ${{ ready: "ok", loading: "warn", error: "bad" }[s.engine_status]}`;
  renderEngine(s);
  $("latency").textContent = s.last_latency_ms == null ? "延遲 —" : `延遲 ${(s.last_latency_ms / 1000).toFixed(2)} 秒`;
  $("fallback").classList.toggle("hidden", !s.fallback_active);

  $("pause").textContent = s.paused ? "繼續辨識" : "暫停辨識";
  $("pause").classList.toggle("paused", s.paused);
  $("visible").textContent = s.visible ? "隱藏字幕" : "顯示字幕";
  $("edit").classList.toggle("on", s.edit_mode);
  $("edit").textContent = s.edit_mode ? "結束編輯並儲存" : "位置編輯模式";

  langButtons($("proj-langs"), s.projection_lang, (lang) => send({ type: "set_projection_lang", lang }));
  if (!previewLang) previewLang = s.projection_lang;
  langButtons($("preview-langs"), previewLang, (lang) => { previewLang = lang; renderState(); updatePreview(); });

  const src = $("source-lang");
  src.replaceChildren(...Object.keys(s.languages).map((code) => new Option(langName(code), code, false, code === s.source_lang)));
  const disp = $("display");
  if (s.displays.length) {
    disp.replaceChildren(...s.displays.map((d) =>
      new Option(`${d.label}（${d.width}×${d.height}${d.primary ? "，主螢幕" : ""}）`, d.id, false, d.id === s.display_id)));
    disp.disabled = false;
  } else {
    disp.replaceChildren(new Option("未連接桌面外殼（瀏覽器模式）", ""));
    disp.disabled = true;
  }

  const prof = $("profile");
  prof.replaceChildren(...s.profiles.map((p) => new Option(p === "default" ? "預設" : p, p, false, p === s.profile)));

  $("hotkeys").replaceChildren(...Object.entries(s.hotkeys).flatMap(([k, v]) => {
    const dt = document.createElement("dt"); dt.textContent = v.replace(/Control/g, "Ctrl").replace(/Up$/, "↑").replace(/Down$/, "↓");
    const dd = document.createElement("dd"); dd.textContent = HOTKEY_LABELS[k] || k;
    return [dt, dd];
  }));

  const counts = Object.entries(s.audience_counts);
  $("audience").textContent = counts.length
    ? `觀眾：${counts.map(([l, n]) => `${langName(l)} ${n} 人`).join("、")}`
    : "目前沒有觀眾連線";
  updatePreview();
}

function renderEngine(s) {
  const hw = s.hardware;
  if (hw) {
    $("hw-summary").textContent = hw.summary;
    $("hw-preset").textContent = `硬體等級：${hw.tier_label}，建議「${MODE_LABELS[hw.recommended_mode]}」模式。${hw.note}`;
  }
  const modes = $("modes");
  if (s.mode === "mock") {
    modes.replaceChildren(Object.assign(document.createElement("span"), { className: "note", textContent: "模擬引擎（--mock），不能切換" }));
  } else {
    modes.replaceChildren(...s.modes.map((m) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = MODE_LABELS[m.id];
      if (m.id === hw?.recommended_mode) b.append(Object.assign(document.createElement("span"), { className: "rec", textContent: "建議" }));
      b.title = m.available ? MODE_HINTS[m.id] : `${MODE_HINTS[m.id]}（${m.reason}）`;
      b.disabled = !m.available;
      b.classList.toggle("on", m.id === s.requested_mode);
      b.onclick = () => send({ type: "set_mode", mode: m.id });
      return b;
    }));
  }
  const note = $("mode-note");
  const autoText = s.requested_mode === "auto" && s.mode !== "mock" ? `自動選擇了「${MODE_LABELS[s.mode]}」模式。` : "";
  note.textContent = s.mode_note || autoText;
  note.classList.toggle("hidden", !note.textContent);
  note.classList.toggle("warn-text", !!s.mode_note);

  const st = $("engine-status");
  st.className = `engine-status ${s.engine_status}`;
  st.textContent = { loading: "⏳ ", ready: "✅ ", error: "❌ " }[s.engine_status] + (s.engine_detail || "");

  const micBlock = $("mic-block"), audioNote = $("audio-note");
  micBlock.classList.toggle("hidden", s.audio_source !== "mic");
  audioNote.classList.toggle("hidden", s.audio_source === "mic");
  audioNote.textContent = s.audio_source === "file" ? "音訊來源：錄音檔（--audio-file）" : "音訊來源：模擬（無聲）";
  renderAssets(s);
  $("keys-block").classList.toggle("hidden", !("deepl" in s.api_keys));
  $("deepl-status").textContent = s.api_keys.deepl ? "✅ 已設定金鑰" : "尚未設定（只用離線模式就不需要）";
  $("deepl-delete").disabled = !s.api_keys.deepl;
  $("version").textContent = s.app_version ? `版本 ${s.app_version}` : "";
  const micErr = $("mic-error");
  const permission = s.audio_error && s.audio_error.includes("隱私權");
  micErr.textContent = !s.audio_error ? ""
    : permission ? s.audio_error : `麥克風無法開啟，請改選其他裝置。（${s.audio_error}）`;
  micErr.classList.toggle("hidden", !s.audio_error);
  if (s.audio_source === "mic") {
    const mic = $("mic");
    const def = s.mic_devices.find((d) => d.default);
    mic.replaceChildren(
      new Option(`系統預設${def ? `（${def.name}）` : ""}`, "", false, !s.audio_device),
      ...s.mic_devices.map((d) => new Option(d.name, d.name, false, d.name === s.audio_device)),
    );
  }
}

function renderAssets(s) {
  $("assets-block").classList.toggle("hidden", !s.assets.length);
  $("assets").replaceChildren(...s.assets.map((a) => {
    const li = document.createElement("li");
    li.classList.toggle("na", !a.applicable);
    const label = Object.assign(document.createElement("span"), { className: "label", textContent: a.label });
    const detail = Object.assign(document.createElement("span"), { className: "detail", textContent: a.detail });
    let act;
    if (a.ready) {
      act = Object.assign(document.createElement("span"), { className: "ok act", textContent: "✅ 就緒" });
    } else if (!a.applicable) {
      act = Object.assign(document.createElement("span"), { className: "act note", textContent: "不需要" });
    } else if (a.action === "install_ollama") {
      act = Object.assign(document.createElement("a"), { className: "button act", textContent: "下載 Ollama", href: a.extra.url, target: "_blank", rel: "noopener" });
    } else if (a.action === "start_ollama") {
      act = Object.assign(document.createElement("button"), { className: "act", textContent: "已開啟，重新檢查" });
      act.onclick = () => send({ type: "refresh_assets" });
    } else {
      act = Object.assign(document.createElement("button"), { className: "act primary", textContent: a.busy ? "下載中…" : "下載" });
      act.disabled = a.busy;
      act.onclick = () => send({ type: "download_asset", asset: a.id });
    }
    li.append(label, act, detail);
    if (a.busy) {
      const bar = document.createElement("progress");
      if (a.progress != null) { bar.max = 1; bar.value = a.progress; }
      li.append(bar);
    }
    if (a.error) li.append(Object.assign(document.createElement("span"), { className: "err", textContent: a.error }));
    return li;
  }));
}

function renderLevel(dbfs) {
  // -60 dBFS .. 0 dBFS -> 0..100%
  const pct = Math.max(0, Math.min(100, ((dbfs + 60) / 60) * 100));
  $("meter-fill").style.width = `${100 - pct}%`; // the element masks the unlit part
}

function renderRecent() {
  const recent = [...segments.values()].slice(-5);
  $("recent").replaceChildren(...recent.map((seg) => {
    const li = document.createElement("li");
    li.className = seg.status;
    const src = document.createElement("div"); src.className = "src"; src.textContent = seg.src_text;
    const tr = document.createElement("div"); tr.className = "tr";
    tr.textContent = seg.tr[state?.projection_lang] || "（翻譯中…）";
    li.append(src, tr);
    return li;
  }));
}

function renderEvents() {
  $("events").replaceChildren(...events.map((e) => {
    const li = document.createElement("li");
    const t = new Date(e.ts * 1000).toLocaleTimeString("zh-TW", { hour12: false });
    li.textContent = `${t} ${EVENT_LABELS[e.kind] || e.kind}${e.detail ? "：" + e.detail : ""}`;
    return li;
  }));
}

// ------------------------------------------------------------ controls --
$("pause").onclick = () => send({ type: "toggle_paused" });
$("visible").onclick = () => send({ type: "toggle_visible" });
$("clear").onclick = () => send({ type: "clear" });
$("edit").onclick = () => send({ type: "toggle_edit_mode" });
$("source-lang").onchange = (e) => send({ type: "set_source_lang", lang: e.target.value });
$("display").onchange = (e) => send({ type: "select_display", display_id: Number(e.target.value) });
$("mic").onchange = (e) => send({ type: "select_mic", device: e.target.value || null });
$("deepl-save").onclick = () => {
  const key = $("deepl-key").value.trim();
  if (!key) return;
  send({ type: "set_api_key", engine: "deepl", key });
  $("deepl-key").value = "";
};
$("deepl-delete").onclick = () => send({ type: "delete_api_key", engine: "deepl" });
$("assets-refresh").onclick = () => send({ type: "refresh_assets" });
$("mic-refresh").onclick = () => send({ type: "refresh_devices" });
$("profile").onchange = (e) => send({ type: "select_profile", profile: e.target.value });
$("save").onclick = () => { send({ type: "save_style" }); flash("已儲存"); };
$("dup").onclick = () => {
  const name = prompt("新設定檔名稱（例如：大會堂投影）");
  if (name) send({ type: "duplicate_profile", name });
};
$("export").onclick = async () => {
  const r = await fetch(`/api/profiles/${encodeURIComponent(state.profile)}`);
  const blob = new Blob([JSON.stringify(await r.json(), null, 2)], { type: "application/json" });
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: `${state.profile}.json` });
  a.click();
  URL.revokeObjectURL(a.href);
};
$("import").onchange = async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  try {
    const data = JSON.parse(await file.text());
    const name = prompt("匯入後的設定檔名稱", data.name || file.name.replace(/\.json$/, ""));
    if (name) send({ type: "import_profile", name, style: data.style || data });
  } catch { flash("檔案格式錯誤"); }
  e.target.value = "";
};
function flash(text) { $("save-note").textContent = text; setTimeout(() => ($("save-note").textContent = ""), 2500); }

// ---------------------------------------------------------- style form --
function buildForm() {
  const form = $("style-form");
  const sets = {};
  for (const [group, key, label, kind, extra] of FIELDS) {
    if (!sets[group]) {
      sets[group] = document.createElement("fieldset");
      const lg = document.createElement("legend"); lg.textContent = GROUPS[group];
      sets[group].append(lg);
      form.append(sets[group]);
    }
    const wrap = document.createElement("label"); wrap.className = "field"; wrap.textContent = label;
    let input;
    if (kind === "select") {
      input = document.createElement("select");
      extra.forEach(([v, l]) => input.append(new Option(l, v)));
    } else {
      input = document.createElement("input");
      input.type = kind === "font" ? "text" : kind;
      if (kind === "font") input.setAttribute("list", "font-list");
      if (extra) Object.assign(input, extra);
    }
    input.dataset.group = group; input.dataset.key = key; input.dataset.kind = kind;
    input.addEventListener("input", onFieldInput);
    wrap.append(input);
    sets[group].append(wrap);
  }
  const list = document.createElement("datalist"); list.id = "font-list";
  FONTS.forEach((f) => list.append(new Option(f)));
  form.append(list);
  loadLocalFonts(list);
}

async function loadLocalFonts(list) {
  if (!window.queryLocalFonts) return;
  try {
    const fonts = await window.queryLocalFonts();
    const families = [...new Set(fonts.map((f) => f.family))].sort();
    list.replaceChildren(...families.map((f) => new Option(f)));
  } catch { /* permission denied: keep the built-in list */ }
}

let patchTimer = null, pending = {};
function onFieldInput(e) {
  const { group, key, kind } = e.target.dataset;
  let value = e.target.value;
  if (kind === "number" || ["font_weight", "max_lines"].includes(key)) {
    if (value === "") return;
    value = Number(value);
  }
  (pending[group] ||= {})[key] = value;
  clearTimeout(patchTimer);
  patchTimer = setTimeout(() => { send({ type: "update_style", patch: pending }); pending = {}; }, 120);
}

function fillForm() {
  for (const input of $("style-form").querySelectorAll("[data-key]")) {
    if (input === document.activeElement) continue;
    input.value = style[input.dataset.group][input.dataset.key];
  }
}

// -------------------------------------------------------------- preview --
const BASE_W = 1920, BASE_H = 1080;
function previewSize() {
  const d = state?.displays.find((x) => x.id === state.display_id);
  // CSS px on the overlay == physical px (the shell zooms by 1/scale_factor).
  return d ? [Math.round(d.width * d.scale_factor), Math.round(d.height * d.scale_factor)] : [BASE_W, BASE_H];
}
function updatePreview() {
  const frame = $("preview");
  const [w, h] = previewSize();
  const url = `/overlay?preview=1&lang=${encodeURIComponent(previewLang || "en")}`;
  if (frame.dataset.url !== url) { frame.src = url; frame.dataset.url = url; }
  frame.style.width = `${w}px`;
  frame.style.height = `${h}px`;
  const wrap = $("preview-wrap");
  wrap.style.aspectRatio = `${w} / ${h}`;
  frame.style.transform = `scale(${wrap.clientWidth / w})`;
}
new ResizeObserver(updatePreview).observe($("preview-wrap"));

buildForm();
