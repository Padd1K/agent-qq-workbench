import { spawn } from "node:child_process";
import { appendFileSync, existsSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const name = "dsh-qq-notify";
export const inject = ["agents"];

const here = path.dirname(fileURLToPath(import.meta.url));
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const bareId = (id) => String(id ?? "").replace(/^session-/, "");
const fullId = (id) => (String(id ?? "").startsWith("session-") ? String(id) : `session-${id}`);

/**
 * DeepSeek Harness host plugin for Agent QQ Workbench.
 *
 * Config (cordis.patch.yml entry):
 *   home      absolute shared state directory (required)
 *   scripts   absolute path to this repository's scripts folder (required)
 *   python    interpreter used for the adapter (default: "python")
 *   agent     sender label shown in QQ (default: "DeepSeek Harness")
 *   portFile  endpoint record (default: <home>/deepseek-endpoint.json)
 */
export function apply(ctx, config = {}) {
  const home = config.home;
  const scripts = config.scripts;
  const python = config.python ?? "python";
  const adapter = config.adapter ?? path.join(here, "adapter.py");
  const agentName = config.agent ?? "DeepSeek Harness";
  const timeoutMs = Number(config.timeoutMs ?? 25000);
  const includeChildren = config.includeChildren === true;
  const log = (message) => {
    try {
      ctx.logger?.info?.(`dsh-qq-notify: ${message}`);
    } catch {}
  };
  if (!home || !scripts || !existsSync(adapter) || !existsSync(path.join(scripts, "notify_qq.py"))) {
    log("state directory, scripts folder or adapter missing; plugin inactive");
    return;
  }

  const portFile = config.portFile ?? path.join(home, "deepseek-endpoint.json");

  const notifyTurn = (agent, turn) => {
    // Delegated child sessions would spam the owner with subagent turns.
    if (!includeChildren && agent?.session?.header?.parentSession) return;
    const header = agent?.session?.header ?? {};
    let text = "";
    try {
      // DSH exposes eventsSnapshot as an array-like object, not a function.
      const snapshot = agent.session.eventsSnapshot ?? agent.session.events ?? [];
      const events = Array.isArray(snapshot)
        ? snapshot
        : Array.isArray(snapshot?.events) ? snapshot.events : [];
      for (let index = events.length - 1; index >= 0; index -= 1) {
        const event = events[index];
        if (event?.type !== "assistant/message") continue;
        const content = event.data?.message?.content ?? event.data?.content ?? [];
        text = content
          .filter((part) => part?.type === "text" && typeof part.text === "string")
          .map((part) => part.text)
          .join("\n");
        if (text) break;
      }
    } catch {}
    if (!text) {
      // Older builds keep the turn transcript on the agent instead of the log.
      try {
        const history = agent?.frozenMessages ?? [];
        for (let index = history.length - 1; index >= 0; index -= 1) {
          const message = history[index];
          if (message?.role && message.role !== "assistant") continue;
          const content = message?.content ?? message?.message?.content ?? [];
          if (typeof content === "string") text = content;
          else if (Array.isArray(content)) {
            text = content.filter((part) => part?.type === "text" && typeof part.text === "string")
              .map((part) => part.text).join("\n");
          }
          if (text) break;
        }
      } catch {}
    }
    const payload = JSON.stringify({
      sessionId: header.id ?? agent?.id ?? "",
      cwd: header.cwd ?? "",
      parentSession: header.parentSession ?? "",
      turn: Number.isFinite(turn) ? turn : null,
      text,
    });
    let child;
    try {
      child = spawn(python, [adapter, "--home", home, "--scripts", scripts, "--agent", agentName,
                             "--payload", payload],
                    { stdio: "ignore", detached: true, windowsHide: true });
    } catch {
      return;
    }
    child.on("error", () => {});
    child.unref();
    setTimeout(() => {
      try {
        child.kill();
      } catch {}
    }, timeoutMs).unref?.();
  };

  ctx.on("agent/turn-stopping", ({ agent, turn }) => {
    notifyTurn(agent, turn);
  });

  const state = (ctx.state ??= {});
  if (!state.server) {
    state.token = `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
    state.server = http.createServer((req, res) => handle(ctx, req, res, state, portFile));
    listen(state, Number(config.injectPort ?? 0), log, portFile);
  } else {
    publish(state, portFile);
  }
}

function publish(state, portFile) {
  try {
    const record = { port: state.port, token: state.token, pid: process.pid, updated: Date.now() };
    const temporary = `${portFile}.${process.pid}.tmp`;
    writeFileSync(temporary, JSON.stringify(record));
    renameSync(temporary, portFile);
  } catch {}
}

function listen(state, port, log, portFile) {
  state.server.once("error", (error) => {
    if (error.code === "EADDRINUSE" && port && port < 18200) listen(state, port + 1, log, portFile);
    else log(`continuation endpoint failed: ${error.message}`);
  });
  state.server.listen(port, "127.0.0.1", () => {
    state.port = state.server.address().port;
    publish(state, portFile);
    log(`continuation endpoint http://127.0.0.1:${state.port}`);
  });
}

function liveSessions(ctx) {
  const out = [];
  try {
    const agents = ctx.get("agents");
    const list = agents?.list?.() ?? agents?.all?.() ?? [];
    for (const agent of list) {
      const header = agent?.session?.header;
      if (!header) continue;
      out.push({ id: bareId(header.id), cwd: header.cwd, parent: header.parentSession ?? null });
    }
  } catch {}
  return out;
}

async function dispatch(ctx, sessionId, text) {
  const controller = ctx.get("sessionController");
  if (!controller?.prompt) throw new Error("session controller unavailable");
  const requestId = `qq-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  await controller.prompt(
    { sessionId: fullId(sessionId), requestId, content: [{ type: "text", text }], mode: "queue" },
    new AbortController().signal,
  );
  return requestId;
}

function handle(ctx, req, res, state, portFile) {
  const reply = (status, value) => {
    res.writeHead(status, { "content-type": "application/json; charset=utf-8" });
    res.end(JSON.stringify(value));
  };
  if (req.headers["x-qq-bridge"] !== state.token) return reply(403, { error: "forbidden" });
  if (req.method === "GET" && req.url === "/health") {
    return reply(200, { ok: true, app: "deepseek", port: state.port, sessions: liveSessions(ctx).length });
  }
  if (req.method === "GET" && req.url === "/sessions") {
    return reply(200, { sessions: liveSessions(ctx) });
  }
  if (req.method !== "POST" || req.url !== "/prompt") return reply(404, { error: "not found" });
  let body = "";
  req.setEncoding("utf8");
  req.on("data", (chunk) => {
    body += chunk;
    if (body.length > 200000) req.destroy();
  });
  req.on("end", async () => {
    let payload;
    try {
      payload = JSON.parse(body);
    } catch {
      return reply(400, { error: "invalid json" });
    }
    const sessionId = bareId(payload.sessionId);
    const text = String(payload.text ?? "");
    if (!UUID.test(sessionId)) return reply(400, { error: "invalid session id" });
    if (!text.trim()) return reply(400, { error: "empty prompt" });
    try {
      const requestId = await dispatch(ctx, sessionId, text);
      reply(200, { accepted: true, requestId });
    } catch (error) {
      try {
        appendFileSync(path.join(os.homedir(), ".dsh", "qq-continuation-errors.log"),
          `${new Date().toISOString()} ${error?.stack ?? error}\n`);
      } catch {}
      reply(500, { error: String(error?.message ?? error) });
    }
  });
}
