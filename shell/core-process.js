// Starts and supervises the Python core (uv run python -m core.main).
const { spawn, execFile } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const REPO_ROOT = path.resolve(__dirname, "..");

// Packaged app: the PyInstaller-built core ships in resources/core/.
function packagedCore() {
  if (!process.resourcesPath) return null;
  const exe = path.join(process.resourcesPath, "core", process.platform === "win32" ? "lso-core.exe" : "lso-core");
  return fs.existsSync(exe) ? exe : null;
}

function findUv() {
  if (process.env.LSO_UV) return process.env.LSO_UV;
  const candidates = [];
  if (process.platform === "win32") {
    const local = process.env.LOCALAPPDATA || "";
    candidates.push(
      path.join(local, "Microsoft", "WinGet", "Links", "uv.exe"),
      path.join(process.env.USERPROFILE || "", ".local", "bin", "uv.exe"),
    );
  } else {
    candidates.push(path.join(process.env.HOME || "", ".local", "bin", "uv"), "/opt/homebrew/bin/uv", "/usr/local/bin/uv");
  }
  return candidates.find((p) => p && fs.existsSync(p)) || "uv";
}

class CoreProcess {
  constructor({ port, args = [], onLog = console.log, onExit = () => {} }) {
    this.port = port;
    this.args = args;
    this.onLog = onLog;
    this.onExit = onExit;
    this.child = null;
    this.stopping = false;
    this.restarts = [];
  }

  start() {
    const frozen = packagedCore();
    const coreArgs = ["--port", String(this.port), "--parent-pid", String(process.pid), ...this.args];
    const cmd = frozen || findUv();
    const args = frozen ? coreArgs : ["run", "python", "-m", "core.main", ...coreArgs];
    this.onLog(`[shell] starting core: ${cmd} ${args.join(" ")}`);
    this.child = spawn(cmd, args, {
      cwd: frozen ? path.dirname(frozen) : REPO_ROOT,
      env: { ...process.env, PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8" },
      windowsHide: true,
    });
    this.child.stdout.on("data", (d) => this.onLog(`[core] ${d.toString().trimEnd()}`));
    this.child.stderr.on("data", (d) => this.onLog(`[core] ${d.toString().trimEnd()}`));
    this.child.on("error", (err) => this.onLog(`[shell] core failed to start: ${err.message}`));
    this.child.on("exit", (code) => {
      this.child = null;
      if (this.stopping) return;
      this.onLog(`[shell] core exited with code ${code}`);
      const now = Date.now();
      this.restarts = this.restarts.filter((t) => now - t < 60_000);
      if (this.restarts.length < 5) {
        this.restarts.push(now);
        setTimeout(() => this.start(), 1000);
      } else {
        this.onExit(code);
      }
    });
  }

  async waitReady(timeoutMs = 60_000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      try {
        const r = await fetch(`http://127.0.0.1:${this.port}/api/health`);
        if (r.ok) return await r.json();
      } catch { /* not up yet */ }
      await new Promise((r) => setTimeout(r, 300));
    }
    throw new Error("core did not become ready");
  }

  stop() {
    this.stopping = true;
    const child = this.child;
    if (!child) return;
    if (process.platform === "win32") {
      // uv spawns python as a child: kill the whole tree.
      execFile("taskkill", ["/pid", String(child.pid), "/T", "/F"], () => {});
    } else {
      child.kill("SIGTERM");
    }
  }
}

module.exports = { CoreProcess, REPO_ROOT };
