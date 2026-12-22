/**
 * Live end-to-end tests: the real plugin code against a real UniMem gateway.
 *
 * Enabled with UNIMEM_LIVE=1. Defaults target the docker-compose integrations
 * deployment (deploy/docker-compose.integrations.yml):
 *   UNIMEM_LIVE_GATEWAY_URL   default http://127.0.0.1:8787
 *   UNIMEM_LIVE_GATEWAY_TOKEN default unimem-integrations-gateway-token-123456
 *
 * Unlike the unit tests nothing is mocked: register() uses the global fetch,
 * so every call crosses HTTP, auth, scoping and persistence for real.
 */
import assert from "node:assert/strict";
import {randomUUID} from "node:crypto";
import {test} from "node:test";
import {register, type PluginApi, type Tool} from "../src/plugin.ts";

const LIVE = process.env.UNIMEM_LIVE === "1";
const URL = process.env.UNIMEM_LIVE_GATEWAY_URL || "http://127.0.0.1:8787";
const TOKEN = process.env.UNIMEM_LIVE_GATEWAY_TOKEN || "unimem-integrations-gateway-token-123456";

function liveHarness(sessionTag: string) {
  const hooks = new Map<string, (event: any, ctx: any) => unknown>();
  const tools = new Map<string, (ctx: any) => Tool | null>();
  const api: PluginApi = {
    pluginConfig: {url: URL, token: TOKEN, recallTimeoutMs: 5000, context: [`live:${sessionTag}`]},
    registerTool: (tool, opts) => { tools.set(opts?.name ?? "", typeof tool === "function" ? tool : () => tool); },
    on: (hook, handler) => { hooks.set(hook, handler); },
  };
  register(api);  // no injected fetch: the real global transport is used
  return {hooks, tools};
}

test("live: full auto-recall/capture/outcome lifecycle against a real gateway", {skip: !LIVE, timeout: 60000}, async () => {
  const tag = randomUUID().slice(0, 8);
  const {hooks, tools} = liveHarness(tag);
  const sessionKey = `live-${tag}`;

  // 1. Store a unique lesson through the real memory_store tool.
  const store = tools.get("memory_store")!({agentId: "live-agent"})!;
  const marker = `openclaw-live-${tag}: always pin the exact dependency version`;
  const stored = await store.execute("t1", {text: marker, memory_type: "procedure"});
  assert.match(stored.content[0]!.text, /stored|recorded|added|fact/i, `store reply: ${stored.content[0]!.text}`);

  // 2. Recall it through the real memory_recall tool.
  const recall = tools.get("memory_recall")!({agentId: "live-agent"})!;
  const recalled = await recall.execute("t2", {query: "pin exact dependency version"});
  assert.ok(
    recalled.content[0]!.text.includes(marker) || /occasion_id/.test(recalled.content[0]!.text),
    `recall reply: ${recalled.content[0]!.text.slice(0, 300)}`,
  );

  // 3. The auto-recall hook round-trips over HTTP without stalling the turn.
  const out = await hooks.get("before_prompt_build")!(
    {prompt: "how should I pin dependencies?"}, {agentId: "live-agent", sessionKey}) as {prependContext?: string} | undefined;
  if (out?.prependContext) {
    assert.match(out.prependContext, /<unimem_memory[^>]*>/);
  }

  // 4. The capture hook records the finished run for real.
  await hooks.get("agent_end")!({
    success: true,
    messages: [{role: "user", content: "q"}, {role: "assistant", content: "use exact versions"}],
  }, {agentId: "live-agent", sessionKey});

  // 5. memory_feedback reports an outcome through the real tool.
  const feedback = tools.get("memory_feedback")!({agentId: "live-agent"})!;
  const recalledAgain = await recall.execute("t3", {query: "dependency pinning"});
  const occasion = /occasion_id:\s*(\S+)/.exec(recalledAgain.content[0]!.text)?.[1];
  if (occasion) {
    const fb = await feedback.execute("t4", {occasion_id: occasion, succeeded: true});
    assert.doesNotMatch(fb.content[0]!.text, /error/i);
  }
});

test("live: unauthorized token is rejected by the real gateway", {skip: !LIVE, timeout: 30000}, async () => {
  const hooks = new Map<string, (event: any, ctx: any) => unknown>();
  const api: PluginApi = {
    pluginConfig: {url: URL, token: "definitely-wrong-token", recallTimeoutMs: 3000},
    registerTool: () => undefined,
    on: (hook, handler) => { hooks.set(hook, handler); },
  };
  register(api);
  // Recall failure must pause auto-recall rather than fail the turn.
  const out = await hooks.get("before_prompt_build")!({prompt: "x"}, {sessionKey: "s"});
  assert.equal(out, undefined);
});
