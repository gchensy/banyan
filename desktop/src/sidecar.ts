// The Python backend as a child process (docs/13 §4.1, §4.2): PyInstaller's onedir build in the
// app's resources, started on a loopback port in desktop mode and stopped with the app.
import { type ChildProcess, spawn } from "node:child_process";
import { existsSync, openSync, closeSync, renameSync, statSync, readFileSync } from "node:fs";
import net from "node:net";
import path from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

import { app } from "electron";

import { t } from "./strings";

export const PREFERRED_PORT = 8010;
const HEALTH_TIMEOUT_MS = 60_000;
const STOP_TIMEOUT_MS = 8_000;
const LOG_ROTATE_BYTES = 5 * 1024 * 1024;

/** Why the sidecar is not running, in one line for the diagnostics page. */
export class StartError extends Error {}

/**
 * 8010 when it is free, so an agent's MCP address (`http://127.0.0.1:8010/mcp`) survives restarts;
 * otherwise any free port. `BANYAN_DESKTOP_PORT` changes the preferred one.
 */
export async function choosePort(): Promise<number> {
  const raw = process.env.BANYAN_DESKTOP_PORT;
  const parsed = raw !== undefined ? Number(raw) : NaN;
  const preferred = Number.isInteger(parsed) && parsed >= 1 && parsed <= 65535 ? parsed : PREFERRED_PORT;
  return (await listenOn(preferred)) ?? (await listenOn(0)) ?? preferred;
}

function listenOn(port: number): Promise<number | null> {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.once("error", () => resolve(null));
    server.listen({ port, host: "127.0.0.1", exclusive: true }, () => {
      const address = server.address();
      const chosen = typeof address === "object" && address ? address.port : null;
      server.close(() => resolve(chosen));
    });
  });
}

interface Command {
  file: string;
  args: string[];
  cwd: string;
  env: Record<string, string>;
}

/** The packaged sidecar; in development the PyInstaller output if it was built, else the backend itself via uv. */
function command(): Command {
  const exe = process.platform === "win32" ? "banyan-sidecar.exe" : "banyan-sidecar";
  const packaged = path.join(process.resourcesPath, "sidecar", exe);
  if (app.isPackaged) return { file: packaged, args: [], cwd: path.dirname(packaged), env: {} };
  const built = path.join(app.getAppPath(), "resources", "sidecar", exe);
  if (existsSync(built)) return { file: built, args: [], cwd: path.dirname(built), env: {} };
  const backend = path.resolve(app.getAppPath(), "..", "backend");
  const web = path.resolve(app.getAppPath(), "..", "web", "out");
  return {
    file: "uv",
    args: ["run", "--project", backend, "banyan"],
    cwd: backend,
    env: existsSync(path.join(web, "index.html")) ? { BANYAN_WEB_DIR: web } : {},
  };
}

/** The system's IANA zone, so "today" in Banyan is the user's today; UTC if the OS has none. */
function timeZone(): string {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return zone && zone.includes("/") && zone !== "Etc/Unknown" ? zone : "UTC";
}

export interface SidecarOptions {
  port: number;
  dataDir: string;
  logFile: string;
  secret: string;
  keyEnv: Record<string, string>;
}

export class Sidecar {
  readonly port: number;
  readonly logFile: string;
  private child: ChildProcess | undefined;
  private exitCode: number | null | undefined;
  private spawnError: NodeJS.ErrnoException | undefined;
  private stopping = false;
  private readonly exited: Promise<void>;
  private resolveExited!: () => void;
  /** Called once if the process ends while it was meant to be running. */
  onUnexpectedExit: ((reason: string) => void) | undefined;

  constructor(private readonly options: SidecarOptions) {
    this.port = options.port;
    this.logFile = options.logFile;
    this.exited = new Promise((resolve) => (this.resolveExited = resolve));
  }

  get pid(): number | undefined {
    return this.child?.pid;
  }

  get origin(): string {
    return `http://127.0.0.1:${this.port}`;
  }

  start(): void {
    const { file, args, cwd, env: extra } = command();
    const env: Record<string, string> = {};
    // Nothing from the user's shell decides where data goes or how this process listens.
    for (const [name, value] of Object.entries(process.env)) {
      const upper = name.toUpperCase();
      if (value !== undefined && !upper.startsWith("BANYAN_") && !upper.startsWith("PYTHON")) env[name] = value;
    }
    Object.assign(env, extra, this.options.keyEnv, {
      BANYAN_DESKTOP: "1",
      BANYAN_DESKTOP_SECRET: this.options.secret,
      BANYAN_DATABASE_URL: "", // always SQLite in the data folder
      BANYAN_TIMEZONE: timeZone(),
      PYTHONUNBUFFERED: "1",
      PYTHONIOENCODING: "utf-8",
    });
    rotate(this.logFile);
    // The log gets the process's own descriptors: no pipe to pump, nothing for this process to do.
    const log = openSync(this.logFile, "a");
    const serve = ["serve", "--host", "127.0.0.1", "--port", String(this.port), "--data-dir", this.options.dataDir];
    try {
      // stdin stays a pipe: the sidecar stops when it closes, so it never outlives the app (banyan/desktop.py).
      this.child = spawn(file, [...args, ...serve], { cwd, env, stdio: ["pipe", log, log], windowsHide: true });
    } finally {
      closeSync(log);
    }
    this.child.stdin?.on("error", () => {});
    this.child.on("error", (error: NodeJS.ErrnoException) => {
      this.spawnError = error;
      this.finish(null);
    });
    this.child.on("exit", (code) => this.finish(code));
  }

  private finish(code: number | null): void {
    if (this.exitCode !== undefined) return;
    this.exitCode = code;
    this.resolveExited();
    if (!this.stopping) this.onUnexpectedExit?.(this.reason());
  }

  get running(): boolean {
    return this.child !== undefined && this.exitCode === undefined;
  }

  /** Polls the public health endpoint until it answers, the process dies, or a minute passes. */
  async waitHealthy(): Promise<void> {
    const deadline = Date.now() + HEALTH_TIMEOUT_MS;
    while (Date.now() < deadline) {
      if (!this.running) throw new StartError(this.reason());
      try {
        const response = await fetch(`${this.origin}/api/v1/health`, { signal: AbortSignal.timeout(2000) });
        // Still ours? A process that lost the race for the port exits; another server would answer.
        if (response.ok && this.running) return;
      } catch {
        // not listening yet
      }
      await Promise.race([sleep(250), this.exited]);
    }
    throw new StartError(t().reasons.timeout);
  }

  /** One line on why it is not running: the spawn error, the exit code, or the log's last line. */
  reason(): string {
    const reasons = t().reasons;
    if (this.spawnError?.code === "ENOENT") return reasons.missing;
    if (this.spawnError) return this.spawnError.message;
    if (this.exitCode === 3) return reasons.port(this.port); // banyan serve: the server never started
    return lastLine(this.logFile) ?? reasons.stopped;
  }

  /** Closes stdin, which the sidecar takes as "shut down cleanly"; kills it if it takes too long. */
  async stop(): Promise<void> {
    this.stopping = true;
    if (!this.running || !this.child) return;
    this.child.stdin?.end();
    const timer = setTimeout(() => {
      if (process.platform === "win32") this.child?.kill();
      else this.child?.kill("SIGKILL");
    }, STOP_TIMEOUT_MS);
    await this.exited;
    clearTimeout(timer);
  }
}

function rotate(file: string): void {
  try {
    if (statSync(file).size > LOG_ROTATE_BYTES) renameSync(file, `${file}.1`);
  } catch {
    // no log yet
  }
}

function lastLine(file: string): string | undefined {
  try {
    const text = readFileSync(file, "utf8");
    const lines = text.slice(-8192).split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    const line = lines.at(-1);
    return line ? line.slice(0, 300) : undefined;
  } catch {
    return undefined;
  }
}
