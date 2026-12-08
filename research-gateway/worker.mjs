import { DurableObject } from "cloudflare:workers";


const offline = {available: false, busy: false, message: "创新点功能暂不可用"};
const jobPath = /^\/api\/ideas\/jobs\/([0-9a-f]{32})$/;

function reply(value, status, origin, site) {
  const headers = {"Cache-Control": "no-store", "Vary": "Origin", "X-Content-Type-Options": "nosniff"};
  if (site && origin === site) Object.assign(headers, {
    "Access-Control-Allow-Origin": site, "Access-Control-Allow-Headers": "Content-Type, Authorization",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS"
  });
  if (status === 204) return new Response(null, {status, headers});
  return Response.json(value, {status, headers});
}

async function authenticated(request, expected) {
  const auth = request.headers.get("Authorization") || "";
  if (!/^Bearer [\w-]{40,80}$/.test(auth) || !/^[a-f0-9]{64}$/.test(expected || "")) return false;
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(auth.slice(7)));
  const hex = Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("");
  return hex === expected;
}

export default {
  async fetch(request, env) {
    const {pathname} = new URL(request.url);
    const origin = request.headers.get("Origin");
    const site = env.ATLAS_ORIGIN;
    if (pathname === "/worker") {
      if (!await authenticated(request, env.WORKER_KEY_SHA256)) return reply({}, 403, origin, site);
    } else {
      if (origin && origin !== site) return reply({}, 403, origin, site);
      if (!["/api/ideas/health", "/api/ideas/jobs"].includes(pathname) && !jobPath.test(pathname))
        return reply({}, 404, origin, site);
      if (request.method === "OPTIONS") return reply(null, 204, origin, site);
    }
    return env.LAB.get(env.LAB.idFromName("paper-atlas")).fetch(request);
  }
};

export class ResearchConnection extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.waiting = new Map();
    ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair('{"ping":1}', '{"pong":1}'));
  }

  async fetch(request) {
    const {pathname, searchParams} = new URL(request.url);
    const origin = request.headers.get("Origin");
    const site = this.env.ATLAS_ORIGIN;
    const worker = this.ctx.getWebSockets("lab").find(ws => ws.readyState === 1);
    if (pathname === "/worker") {
      if (request.headers.get("Upgrade")?.toLowerCase() !== "websocket") return reply({}, 426);
      if (worker) return reply({}, 409);
      const pair = new WebSocketPair();
      this.ctx.acceptWebSocket(pair[1], ["lab"]);
      return new Response(null, {status: 101, webSocket: pair[0]});
    }
    if (!worker || this.waiting.size >= 24) return reply(offline, 503, origin, site);
    let payload;
    if (request.method === "GET" && pathname === "/api/ideas/health") {
      payload = {op: "health", nonce: searchParams.get("nonce") || ""};
    } else if (request.method === "POST" && pathname === "/api/ideas/jobs") {
      const bytes = Number(request.headers.get("Content-Length") || 0);
      if (bytes < 1 || bytes > 12000) return reply({}, 400, origin, site);
      try {
        const body = await request.json();
        if (!body || typeof body.question !== "string" || body.question.length > 1200) throw Error();
        payload = {op: "submit", body};
      } catch { return reply({}, 400, origin, site); }
    } else if (request.method === "GET" && jobPath.test(pathname)) {
      payload = {op: "result", id: jobPath.exec(pathname)[1]};
    } else return reply({}, 405, origin, site);
    const auth = request.headers.get("Authorization") || "";
    payload.token = auth.startsWith("Bearer ") ? auth.slice(7, 263) : "";
    const ref = crypto.randomUUID();
    let timer;
    try {
      const [data, code] = await new Promise(resolve => {
        this.waiting.set(ref, resolve);
        timer = setTimeout(() => resolve([offline, 503]), 5500);
        worker.send(JSON.stringify({...payload, ref}));
      });
      return reply(data, code, origin, site);
    } catch { return reply(offline, 503, origin, site); }
    finally { clearTimeout(timer); this.waiting.delete(ref); }
  }

  webSocketMessage(socket, message) {
    if (typeof message !== "string" || message.length > 700000) return;
    try {
      const result = JSON.parse(message);
      if ([200, 201, 400, 403, 404, 409, 503].includes(result.code))
        this.waiting.get(result.ref)?.([result.data, result.code]);
    } catch { socket.close(1003, "Invalid response"); }
  }

  webSocketClose() {
    for (const resolve of this.waiting.values()) resolve([offline, 503]);
    this.waiting.clear();
  }

  webSocketError(socket) {
    this.webSocketClose();
    try { socket.close(1011, "Disconnected"); } catch {}
  }
}
