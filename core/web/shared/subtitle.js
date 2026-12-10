// Shared subtitle rendering: used by the projection overlay, the control-panel
// preview and (M3) the audience page. Style schema: core/style.py.

export const CJK = new Set(["zh", "ja", "ko"]);
export const isCjk = (lang) => CJK.has(String(lang || "").split("-")[0]);

function hexToRgba(hex, alpha) {
  const m = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(hex || "");
  if (!m) return hex;
  let h = m[1];
  if (h.length === 3) h = h.split("").map((c) => c + c).join("");
  const n = parseInt(h, 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

/** Apply text/readability/behavior style as CSS variables on `el`. */
export function applyTextStyle(el, style) {
  const t = style.text, r = style.readability, b = style.behavior;
  const s = el.style;
  s.setProperty("--font-family", t.font_family);
  s.setProperty("--font-size", `${t.font_size_px}px`);
  s.setProperty("--font-weight", t.font_weight);
  s.setProperty("--color", t.color);
  s.setProperty("--line-height", t.line_height);
  s.setProperty("--align", t.align);
  s.setProperty("--max-lines", t.max_lines);
  s.setProperty("--stroke", `${r.stroke_width_px * 2}px ${r.stroke_color}`);
  s.setProperty("--shadow", r.shadow || "none");
  s.setProperty("--box-bg", hexToRgba(r.box_color, r.box_opacity));
  s.setProperty("--box-padding", `${r.box_padding_px}px`);
  s.setProperty("--box-radius", `${r.box_radius_px}px`);
  s.setProperty("--partial-opacity", b.partial_opacity);
  el.dataset.wrap = b.wrap;
}

/**
 * Position the box inside its stage (SPEC §4.2). Offsets are % of the stage and
 * point inward from the anchored edge; on a centered axis +x is right, +y is down.
 */
export function applyPosition(box, pos) {
  const [v, h] = pos.anchor.split("-");
  const s = box.style;
  s.width = `${pos.width_pct}%`;
  s.left = s.right = s.top = s.bottom = "auto";
  let tx = "0", ty = "0";
  if (h === "left") s.left = `${pos.offset_x_pct}%`;
  else if (h === "right") s.right = `${pos.offset_x_pct}%`;
  else { s.left = `calc(50% + ${pos.offset_x_pct}%)`; tx = "-50%"; }
  if (v === "top") s.top = `${pos.offset_y_pct}%`;
  else if (v === "bottom") s.bottom = `${pos.offset_y_pct}%`;
  else { s.top = `calc(50% + ${pos.offset_y_pct}%)`; ty = "-50%"; }
  s.transform = `translate(${tx}, ${ty})`;
}

/** Inverse of applyPosition: box rect (px) in a stage -> offsets for `anchor`. */
export function positionFromRect(rect, stage, anchor, widthPct) {
  const [v, h] = anchor.split("-");
  const W = stage.width, H = stage.height;
  const pct = (x, total) => Math.round((x / total) * 1000) / 10;
  let x, y;
  if (h === "left") x = pct(rect.left, W);
  else if (h === "right") x = pct(W - rect.right, W);
  else x = pct(rect.left + rect.width / 2 - W / 2, W);
  if (v === "top") y = pct(rect.top, H);
  else if (v === "bottom") y = pct(H - rect.bottom, H);
  else y = pct(rect.top + rect.height / 2 - H / 2, H);
  return { anchor, offset_x_pct: x, offset_y_pct: y, width_pct: widthPct };
}

/** Render lines [{id, status, lang, text}] into `el` (oldest first). */
export function renderLines(el, lines) {
  el.replaceChildren();
  lines.forEach((line, i) => {
    const span = document.createElement("span");
    span.className = `seg ${line.status}`;
    span.lang = line.lang;
    span.textContent = line.text;
    if (i > 0) el.append(document.createTextNode(isCjk(line.lang) ? "" : " "));
    el.append(span);
  });
  const lang = lines.length ? lines[lines.length - 1].lang : "";
  el.lang = lang;
  el.dataset.script = isCjk(lang) ? "cjk" : "latin";
}

/** WebSocket with automatic reconnect. `onMessage(msg)` gets parsed JSON. */
export function connect(path, { onMessage, onStatus }) {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  let ws, delay = 500, closed = false;
  const api = {
    send(obj) {
      if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
    },
    close() { closed = true; ws && ws.close(); },
  };
  const open = () => {
    ws = new WebSocket(`${proto}://${location.host}${path}`);
    ws.onopen = () => { delay = 500; onStatus && onStatus(true); };
    ws.onmessage = (ev) => onMessage(JSON.parse(ev.data));
    ws.onclose = () => {
      onStatus && onStatus(false);
      if (!closed) setTimeout(open, delay = Math.min(delay * 2, 5000));
    };
  };
  open();
  return api;
}
