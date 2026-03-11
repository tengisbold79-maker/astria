/**
 * Tiny logger that won't break runtime.
 * - In dev: logs everything.
 * - In prod: logs INFO/WARN/ERROR (unless NEXT_PUBLIC_LOG_LEVEL overrides).
 *
 * Usage:
 *   import { log } from "@/lib/logger";
 *   log.info("msg", { any: "context" });
 */
import { v4 as uuidv4 } from "uuid";

type LogLevel = "debug" | "info" | "warn" | "error";

const levelOrder: Record<LogLevel, number> = {
  debug: 10,
  info: 20,
  warn: 30,
  error: 40,
};

function getLevel(): LogLevel {
  const env = process.env.NEXT_PUBLIC_LOG_LEVEL as LogLevel | undefined;
  if (env && levelOrder[env]) return env;
  // default
  return process.env.NODE_ENV === "production" ? "info" : "debug";
}

const currentLevel = getLevel();

function shouldLog(level: LogLevel) {
  return levelOrder[level] >= levelOrder[currentLevel];
}

function safeJson(v: any) {
  try {
    return JSON.stringify(v);
  } catch {
    return String(v);
  }
}

function fmtCtx(ctx?: any) {
  if (ctx === undefined) return "";
  if (typeof ctx === "string") return ctx;
  return safeJson(ctx);
}

export const log = {
  debug: (msg: string, ctx?: any) => {
    if (!shouldLog("debug")) return;
    console.debug(`[FE][DEBUG] ${msg}`, ctx ?? "");
  },
  info: (msg: string, ctx?: any) => {
    if (!shouldLog("info")) return;
    console.info(`[FE][INFO] ${msg}`, ctx ?? "");
  },
  warn: (msg: string, ctx?: any) => {
    if (!shouldLog("warn")) return;
    console.warn(`[FE][WARN] ${msg}`, ctx ?? "");
  },
  error: (msg: string, ctx?: any) => {
    if (!shouldLog("error")) return;
    console.error(`[FE][ERROR] ${msg}`, ctx ?? "");
  },
};

/**
 * ID helper
 * - crypto.randomUUID байвал ашиглана
 * - байхгүй бол uuid v4 library руу унана
 */
export function makeId() {
  if (typeof globalThis !== "undefined") {
    const c: any = (globalThis as any).crypto;
    if (c?.randomUUID) return c.randomUUID();
  }
  return uuidv4();
}

/**
 * Fetch wrapper that logs timing + status.
 */
export async function apiFetch(input: RequestInfo | URL, init?: RequestInit) {
  // ✅ crypto.randomUUID() биш makeId() ашиглана
  const existingRid =
    init?.headers &&
    (init.headers instanceof Headers
      ? init.headers.get("x-request-id")
      : (init.headers as any)["x-request-id"]);

  const rid = existingRid || makeId();

  const headers = new Headers(init?.headers || {});
  headers.set("x-request-id", rid);

  const start = Date.now();
  log.info("api_fetch_start", { rid, url: String(input), method: init?.method || "GET" });

  try {
    const res = await fetch(input, { ...(init || {}), headers });
    const ms = Date.now() - start;
    log.info("api_fetch_end", { rid, status: res.status, ms, url: String(input) });
    return res;
  } catch (e) {
    const ms = Date.now() - start;
    log.error("api_fetch_fail", { rid, ms, url: String(input), err: String(e) });
    throw e;
  }
}