/** Minimal UniMem gateway client used by the OpenClaw plugin (no runtime dependencies). */

export interface GatewayOptions {
  url: string;
  token?: string;
  context?: string[];
  fetch?: typeof globalThis.fetch;
}

export interface Evidence { id: string; text: string; sources?: string[]; layer?: string }
export interface Recall { context: string; evidence: Evidence[]; occasion_id: string; tokens_estimate?: number }
export interface Turn { context: string; injected?: string[]; session_id?: string }

const LOOPBACK = new Set(["localhost", "127.0.0.1", "[::1]"]);
const MAX_RESPONSE_BYTES = 8 * 1024 * 1024;

function isLinkLocalOrMetadata(hostname: string): boolean {
  const host = hostname.toLowerCase().replace(/^\[|\]$/g, "");
  const mapped = /^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/.exec(host);
  const v4 = mapped
    ? [parseInt(mapped[1]!, 16) >> 8, parseInt(mapped[1]!, 16) & 255, parseInt(mapped[2]!, 16) >> 8, parseInt(mapped[2]!, 16) & 255].join(".")
    : host;
  if (/^169\.254\.\d{1,3}\.\d{1,3}$/.test(v4)) return true;
  if (/^fe[89ab][0-9a-f]:/.test(host)) return true;
  return host === "fd00:ec2::254";
}

function isPrivateIpv4Literal(host: string): boolean {
  // The WHATWG URL parser has already normalized legacy spellings (hex, octal,
  // integer, collapsed parts) into canonical dotted decimal at this point.
  const match = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (!match) return false;
  const a = Number(match[1]);
  const b = Number(match[2]);
  return (
    a === 10 ||
    a === 127 ||
    a === 0 ||
    (a === 172 && b >= 16 && b <= 31) ||
    (a === 192 && b === 168) ||
    (a === 100 && b >= 64 && b <= 127) // CGNAT shared address space
  );
}

function isPrivateIpv6Literal(host: string): boolean {
  const h = host.toLowerCase().replace(/^\[|\]$/g, "");
  if (h === "::1") return true;
  // fc00::/7 unique-local — cheap prefix test on the first hextet
  const first = h.split(":", 1)[0]!;
  if (/^[0-9a-f]{1,4}$/.test(first) && (parseInt(first, 16) & 0xfe00) === 0xfc00) return true;
  // IPv4-mapped ::ffff:a.b.c.d
  const mapped = /^::ffff:(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(h);
  if (mapped) return isPrivateIpv4Literal(mapped.slice(1).join("."));
  return false;
}

const BLOCKED_METADATA_HOSTS = new Set([
  "metadata",
  "metadata.google.internal",
  "metadata.goog",
  "100.100.100.200",
]);

function isInherentlyLocalHost(hostname: string): boolean {
  // Hosts whose resolution is operator-controlled by construction: single-label
  // container-service names, the ICANN-reserved .internal suffix (docker's
  // host.docker.internal idiom) and private/loopback IP literals. Public DNS
  // can never legitimately resolve these, so plaintext HTTP inside the trust
  // boundary is the intended transport — link-local and cloud-metadata targets
  // stay forbidden everywhere.
  const host = hostname.toLowerCase().replace(/^\[|\]$/g, "").replace(/\.+$/, "");
  if (BLOCKED_METADATA_HOSTS.has(host)) return false;
  if (isPrivateIpv4Literal(host) || isPrivateIpv6Literal(host)) return true;
  if (/^[a-z0-9-]+$/.test(host)) return true; // single-label service name
  return host.endsWith(".internal") && host.length > ".internal".length;
}

export function validateGatewayUrl(raw: string): string {
  const url = new URL(raw);
  const host = url.hostname.toLowerCase().replace(/^\[|\]$/g, "").replace(/\.+$/, "");
  if (url.username || url.password || url.search || url.hash) {
    throw new Error("UniMem gateway URL must not embed credentials, a query or a fragment");
  }
  if (BLOCKED_METADATA_HOSTS.has(host) || isLinkLocalOrMetadata(host) || host.startsWith("0.")) {
    throw new Error("UniMem gateway URL must not target a link-local or cloud-metadata address");
  }
  if (
    url.protocol !== "https:" &&
    !(url.protocol === "http:" && (LOOPBACK.has(host) || isInherentlyLocalHost(host)))
  ) {
    throw new Error("UniMem gateway URL must use HTTPS unless it targets a loopback or private-network host");
  }
  return url.href.replace(/\/+$/, "");
}

export class UniMemGateway {
  readonly url: string;
  readonly context: string[];
  private readonly token: string;
  private readonly transport: typeof globalThis.fetch;

  constructor(options: GatewayOptions) {
    this.url = validateGatewayUrl(options.url);
    this.token = options.token ?? "";
    this.context = [...new Set(options.context ?? [])];
    this.transport = options.fetch ?? globalThis.fetch;
  }

  async call<T>(operation: string, data: Record<string, unknown>, timeoutMs = 10000, extraContext: string[] = []): Promise<T> {
    const context = [...new Set([...this.context, ...extraContext])];
    const response = await this.transport(`${this.url}/v1/memory/${operation}`, {
      method: "POST",
      redirect: "manual",
      signal: AbortSignal.timeout(timeoutMs),
      headers: {"Content-Type": "application/json", ...(this.token ? {Authorization: `Bearer ${this.token}`} : {})},
      body: JSON.stringify({...data, context}),
    });
    let text = "";
    if (response.body) {
      const reader = response.body.getReader();
      const chunks: Uint8Array[] = [];
      let totalBytes = 0;
      try {
        while (true) {
          const {done, value} = await reader.read();
          if (done) break;
          totalBytes += value.byteLength;
          if (totalBytes > MAX_RESPONSE_BYTES) {
            await reader.cancel();
            throw new Error("UniMem response too large");
          }
          chunks.push(value);
        }
      } finally {
        reader.releaseLock();
      }
      const merged = new Uint8Array(totalBytes);
      let offset = 0;
      for (const chunk of chunks) {
        merged.set(chunk, offset);
        offset += chunk.byteLength;
      }
      text = new TextDecoder().decode(merged);
    } else {
      text = await response.text();
      if (new TextEncoder().encode(text).byteLength > MAX_RESPONSE_BYTES) {
        throw new Error("UniMem response too large");
      }
    }
    if (!response.ok) {
      let detail = "";
      try {
        const error = (JSON.parse(text) as {error?: unknown}).error;
        detail = typeof error === "string" ? error
          : error && typeof error === "object" ? String((error as {message?: unknown}).message ?? (error as {code?: unknown}).code ?? "")
          : "";
      } catch { /* not JSON */ }
      throw new Error(`UniMem gateway returned HTTP ${response.status}${detail ? `: ${detail}` : ""}`);
    }
    const value: unknown = JSON.parse(text);
    if (value === null || typeof value !== "object" || Array.isArray(value)) throw new Error("UniMem response must be an object");
    return value as T;
  }

  /** Capture the user's turn and retrieve the memory that should accompany it. */
  turn(session: string, query: string, options: {budget?: number; timeoutMs?: number; context?: string[]} = {}) {
    return this.call<Turn>("turn", {session_id: session, query, text: query, budget: options.budget ?? 600},
      options.timeoutMs, options.context);
  }

  /** Record how the run ended so UniMem can measure which memories helped. */
  finish(session: string, response: string, succeeded: boolean, context: string[] = []) {
    return this.call<Record<string, unknown>>("turn", {
      session_id: session, query: "", event: "SessionEnd", budget: 0,
      payload: {response: response.slice(0, 20000), succeeded},
    }, 5000, context);
  }

  reflect(query: string, budget = 600, context: string[] = [], timeoutMs = 10000) {
    return this.call<Recall>("reflect", {query, budget}, timeoutMs, context);
  }

  add(text: string, memoryType = "general", context: string[] = []) {
    return this.call<{facts: Record<string, unknown>[]}>("add", {text, local: true, memory_type: memoryType}, 10000, context);
  }

  outcome(occasionId: string, result: {succeeded: boolean} | {reward: number}, context: string[] = []) {
    return this.call<{recorded: boolean}>("outcome", {occasion_id: occasionId, ...result}, 10000, context);
  }
}
