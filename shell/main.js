// Electron shell: overlay window (transparent, click-through, always on top),
// control window, tray, global shortcuts. Talks to core over /ws/control.
//
// Usage: npm run dev [-- --mock] [-- --audio-file path.wav] [-- --no-core] [-- --port 8765]
const { app, BrowserWindow, Tray, Menu, globalShortcut, screen, nativeImage } = require("electron");
const { CoreProcess } = require("./core-process");

const argv = process.argv.slice(1);
const argValue = (name) => {
  const i = argv.indexOf(name);
  return i >= 0 ? argv[i + 1] : undefined;
};
const PORT = Number(argValue("--port") || process.env.LSO_PORT || 8765);
const BASE = `http://127.0.0.1:${PORT}`;
const KEEP_ON_TOP_MS = 2000;
const IS_MAC = process.platform === "darwin";
// macOS: run as an accessory app (menu-bar icon only, no Dock icon) so the overlay can
// float over other apps' fullscreen Spaces. --dock keeps a regular Dock app for debugging.
const MAC_DOCK = argv.includes("--dock");

const HOTKEY_COMMANDS = {
  toggle_visible: { type: "toggle_visible" },
  toggle_pause: { type: "toggle_paused" },
  cycle_lang: { type: "cycle_lang" },
  clear: { type: "clear" },
  toggle_edit: { type: "toggle_edit_mode" },
  font_up: { type: "font_step", delta: 1 },
  font_down: { type: "font_step", delta: -1 },
};

let core = null;
let overlay = null;
let control = null;
let tray = null;
let ws = null;
let state = null;
let registeredHotkeys = "";
let quitting = false;

if (!app.requestSingleInstanceLock()) {
  app.quit();
}
app.on("second-instance", () => showControl());

// ---------------------------------------------------------------- core --
function coreArgs() {
  const args = [];
  if (argv.includes("--mock")) args.push("--mock");
  const audio = argValue("--audio-file");
  if (audio) args.push("--audio-file", audio);
  return args;
}

// ------------------------------------------------------------- overlay --
function targetDisplay() {
  const displays = screen.getAllDisplays();
  const wanted = state?.display_id;
  return displays.find((d) => d.id === wanted)
    || displays.find((d) => d.id !== screen.getPrimaryDisplay().id)
    || screen.getPrimaryDisplay();
}

function createOverlay() {
  const d = targetDisplay();
  overlay = new BrowserWindow({
    ...d.bounds,
    // macOS: a non-activating NSPanel can sit above other apps' fullscreen Spaces.
    ...(IS_MAC ? { type: "panel" } : {}),
    transparent: true,
    backgroundColor: "#00000000",
    frame: false,
    focusable: false, // never steal focus from the presentation
    skipTaskbar: true,
    alwaysOnTop: true,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    hasShadow: false,
    show: false,
    webPreferences: { backgroundThrottling: false },
  });
  overlay.setIgnoreMouseEvents(true, { forward: true });
  pinOverlay();
  if (IS_MAC && MAC_DOCK) {
    // Regular (Dock) app: Electron must briefly make it a UIElement for this to stick.
    overlay.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  }
  overlay.webContents.on("did-finish-load", () => applyZoom());
  overlay.loadURL(`${BASE}/overlay`);
  overlay.once("ready-to-show", () => {
    overlay.showInactive();
    if (IS_MAC) {
      console.log(
        `[shell] overlay: type=panel allWorkspaces=${overlay.isVisibleOnAllWorkspaces()} ` +
        `alwaysOnTop=${overlay.isAlwaysOnTop()} activationPolicy=${MAC_DOCK ? "regular" : "accessory"}`,
      );
    }
  });

  // PowerPoint slideshows can grab the top of the z-order: re-assert regularly.
  setInterval(() => {
    if (!overlay || overlay.isDestroyed()) return;
    pinOverlay();
    overlay.moveTop();
  }, KEEP_ON_TOP_MS);
}

function pinOverlay() {
  overlay.setAlwaysOnTop(true, "screen-saver");
  if (IS_MAC && !MAC_DOCK) {
    // Join every Space, including other apps' fullscreen Spaces (Keynote, Chrome, Safari).
    // The app is already an accessory (no Dock icon), so Electron need not flip the
    // process type back and forth, which would flash the Dock icon every 2 s.
    overlay.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true, skipTransformProcessType: true });
  }
}

function applyZoom() {
  if (!overlay || overlay.isDestroyed()) return;
  // Make CSS px == physical px so font sizes match the projector resolution.
  overlay.webContents.setZoomFactor(1 / targetDisplay().scaleFactor);
}

function placeOverlay() {
  if (!overlay || overlay.isDestroyed()) return;
  const d = targetDisplay();
  const b = overlay.getBounds();
  if (b.x !== d.bounds.x || b.y !== d.bounds.y || b.width !== d.bounds.width || b.height !== d.bounds.height) {
    overlay.setBounds(d.bounds);
  }
  applyZoom();
}

function setEditMode(on) {
  if (!overlay || overlay.isDestroyed()) return;
  // Edit mode temporarily disables click-through so the box can be dragged.
  overlay.setIgnoreMouseEvents(!on, { forward: true });
}

// ------------------------------------------------------------- control --
function showControl() {
  if (control && !control.isDestroyed()) {
    control.show();
    if (IS_MAC) app.focus({ steal: true }); // accessory apps are not activated by show()
    control.focus();
    return;
  }
  control = new BrowserWindow({
    width: 1280,
    height: 860,
    title: "即時字幕控制台",
    autoHideMenuBar: true,
  });
  control.loadURL(`${BASE}/control`);
  if (IS_MAC) app.focus({ steal: true });
  control.on("close", (e) => {
    if (!quitting) {
      e.preventDefault();
      control.hide();
    }
  });
}

// ---------------------------------------------------------------- tray --
function trayIcon() {
  const size = 16;
  const buf = Buffer.alloc(size * size * 4);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const i = (y * size + x) * 4;
      const bar = y >= 10 && y <= 13 && x >= 2 && x <= 13; // subtitle bar
      const frame = x === 0 || x === size - 1 || y === 0 || y === size - 1;
      const [b, g, r, a] = bar ? [255, 255, 255, 255] : frame ? [235, 99, 37, 255] : [60, 40, 20, 220];
      buf.writeUInt8(b, i); buf.writeUInt8(g, i + 1); buf.writeUInt8(r, i + 2); buf.writeUInt8(a, i + 3);
    }
  }
  return nativeImage.createFromBitmap(buf, { width: size, height: size });
}

function updateTray() {
  if (!tray) return;
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: "開啟控制台", click: showControl },
    { type: "separator" },
    { label: state?.visible === false ? "顯示字幕" : "隱藏字幕", click: () => send(HOTKEY_COMMANDS.toggle_visible) },
    { label: state?.paused ? "繼續辨識" : "暫停辨識", click: () => send(HOTKEY_COMMANDS.toggle_pause) },
    { label: "清除畫面字幕", click: () => send(HOTKEY_COMMANDS.clear) },
    { type: "separator" },
    { label: "結束", click: () => { quitting = true; app.quit(); } },
  ]));
  tray.setToolTip(state?.paused ? "即時字幕（已暫停）" : "即時字幕");
}

// ------------------------------------------------------------ hotkeys --
function registerHotkeys(hotkeys) {
  const key = JSON.stringify(hotkeys);
  if (key === registeredHotkeys) return;
  registeredHotkeys = key;
  globalShortcut.unregisterAll();
  for (const [action, accel] of Object.entries(hotkeys)) {
    const cmd = HOTKEY_COMMANDS[action];
    if (!cmd || !accel) continue;
    const accelerator = process.platform === "darwin" ? accel.replace(/Control\+Alt/g, "Command+Alt") : accel;
    if (!globalShortcut.register(accelerator, () => send(cmd))) {
      console.warn(`[shell] could not register shortcut ${accelerator} (${action}); another app may own it`);
    }
  }
}

// ---------------------------------------------------- core connection --
function send(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
}

function displaysPayload() {
  const primary = screen.getPrimaryDisplay().id;
  return screen.getAllDisplays().map((d, i) => ({
    id: d.id,
    label: d.label || `螢幕 ${i + 1}`,
    width: d.bounds.width,
    height: d.bounds.height,
    scale_factor: d.scaleFactor,
    primary: d.id === primary,
  }));
}

function connectControl() {
  ws = new WebSocket(`ws://127.0.0.1:${PORT}/ws/control`);
  ws.onopen = () => send({ type: "shell_displays", displays: displaysPayload() });
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type !== "state") return;
    const prev = state;
    state = msg.state;
    if (!prev || prev.display_id !== state.display_id) placeOverlay();
    if (!prev || prev.edit_mode !== state.edit_mode) setEditMode(state.edit_mode);
    registerHotkeys(state.hotkeys);
    updateTray();
  };
  ws.onclose = () => {
    if (!quitting) setTimeout(connectControl, 1000);
  };
  ws.onerror = () => {};
}

// ---------------------------------------------------------------- app --
app.whenReady().then(async () => {
  if (IS_MAC && !MAC_DOCK) app.setActivationPolicy("accessory");
  tray = new Tray(trayIcon());
  tray.on("click", showControl);
  updateTray();

  if (!argv.includes("--no-core")) {
    core = new CoreProcess({ port: PORT, args: coreArgs(), onExit: () => app.quit() });
    core.start();
  }
  try {
    await (core ? core.waitReady() : new CoreProcess({ port: PORT }).waitReady());
  } catch (err) {
    console.error(`[shell] ${err.message}`);
    quitting = true;
    app.quit();
    return;
  }

  connectControl();
  createOverlay();
  showControl();

  const onDisplaysChanged = () => {
    send({ type: "shell_displays", displays: displaysPayload() });
    placeOverlay();
  };
  screen.on("display-added", onDisplaysChanged);
  screen.on("display-removed", onDisplaysChanged);
  screen.on("display-metrics-changed", onDisplaysChanged);
});

app.on("window-all-closed", (e) => e.preventDefault()); // keep running in the tray
app.on("before-quit", () => {
  quitting = true;
  globalShortcut.unregisterAll();
  if (core) core.stop();
});
