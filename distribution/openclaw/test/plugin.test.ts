import assert from "node:assert/strict";
import {test} from "node:test";
import {register, stripMemoryBlocks, wrapMemory, type PluginApi, type Tool} from "../src/plugin.ts";
import {validateGatewayUrl} from "../src/client.ts";

interface Call { url: string; body: Record<string, unknown>; auth: string }

function harness(config: Record<string, unknown> = {}, reply: (op: string) => unknown = () => ({context: "use v2 refunds"})) {
  const calls: Call[] = [];
  const hooks = new Map<string, (event: any, ctx: any) => unknown>();
  const tools = new Map<string, (ctx: any) => Tool | null>();
  const fetch = (async (url: string, init: RequestInit) => {
    calls.push({url, body: JSON.parse(String(init.body)), auth: String((init.headers as Record<string, string>).Authorization ?? "")});
    const op = url.split("/").pop()!;
    return new Response(JSON.stringify(reply(op)), {status: 200});
  }) as unknown as typeof globalThis.fetch;
  const api: PluginApi = {
    pluginConfig: {token: "secret", ...config},
    registerTool: (tool, opts) => { tools.set(opts?.name ?? "", typeof tool === "function" ? tool : () => tool); },
    on: (hook, handler) => { hooks.set(hook, handler); },
  };
  register(api, {fetch, isIncognito: key => key.startsWith("incognito:")});
  return {calls, hooks, tools};
}

test("auto-recall prepends wrapped memory scoped to the agent", async () => {
  const {calls, hooks} = harness();
  const out = await hooks.get("before_prompt_build")!({prompt: "How are refunds issued?"}, {agentId: "a1", sessionKey: "s1"});
  assert.deepEqual(Object.keys(out as object), ["prependContext"]);
  assert.match((out as {prependContext: string}).prependContext, /<unimem_memory[^>]*>\nuse v2 refunds\n<\/unimem_memory>/);
  assert.equal(calls[0]!.url, "http://127.0.0.1:8787/v1/memory/turn");
  assert.deepEqual(calls[0]!.body.context, ["agent:a1"]);
  assert.equal(calls[0]!.body.session_id, "s1");
  assert.equal(calls[0]!.auth, "Bearer secret");
});

test("incognito sessions and denied tool authority are never recalled or captured", async () => {
  const {calls, hooks} = harness();
  assert.equal(await hooks.get("before_prompt_build")!({prompt: "x"}, {sessionKey: "incognito:1"}), undefined);
  assert.equal(await hooks.get("before_prompt_build")!({prompt: "x"}, {toolAuthority: {allows: () => false}}), undefined);
  await hooks.get("agent_end")!({success: true, messages: [{role: "assistant", content: "done"}]}, {sessionKey: "incognito:1"});
  assert.equal(calls.length, 0);
});

test("agent_end captures the final answer and outcome without re-capturing recalled memory", async () => {
  const {calls, hooks} = harness();
  await hooks.get("agent_end")!({
    success: false,
    messages: [{role: "user", content: "q"}, {role: "assistant", content: [{type: "text", text: "<unimem_memory>old</unimem_memory>answer"}]}],
  }, {sessionKey: "s"});
  assert.equal(calls.length, 1);
  assert.equal(calls[0]!.body.event, "SessionEnd");
  assert.deepEqual(calls[0]!.body.payload, {response: "answer", succeeded: false});
});

test("recall failure pauses auto-recall instead of failing the turn", async () => {
  const {calls, hooks} = harness({}, () => { throw new Error("down"); });
  assert.equal(await hooks.get("before_prompt_build")!({prompt: "a"}, {}), undefined);
  assert.equal(await hooks.get("before_prompt_build")!({prompt: "b"}, {}), undefined);
  assert.equal(calls.length, 2);  // turn + reflect once, then paused
});

test("the run outcome is reported for the occasion auto-recall showed", async () => {
  const {calls, hooks} = harness({}, op => op === "reflect" ? {context: "fact: v2 api", occasion_id: "occ-9"}
    : op === "turn" ? {context: "lesson: verify owner"} : {recorded: true});
  const out = await hooks.get("before_prompt_build")!({prompt: "refund?"}, {sessionKey: "s"}) as {prependContext: string};
  assert.match(out.prependContext, /lesson: verify owner\n\nfact: v2 api/);
  await hooks.get("agent_end")!({success: true, messages: [{role: "assistant", content: "done"}]}, {sessionKey: "s"});
  const outcome = calls.find(c => c.url.endsWith("/outcome"))!;
  assert.deepEqual(outcome.body, {occasion_id: "occ-9", succeeded: true, context: []});
  calls.length = 0;
  await hooks.get("agent_end")!({success: true, messages: [{role: "assistant", content: "again"}]}, {sessionKey: "s"});
  assert.ok(!calls.some(c => c.url.endsWith("/outcome")), "an occasion is reported once");
});

test("tools recall with an occasion and report exactly one outcome", async () => {
  const {calls, tools} = harness({}, op => op === "reflect" ? {context: "lesson", evidence: [], occasion_id: "occ-1"} : {recorded: true});
  const recall = tools.get("memory_recall")!({agentId: "a"})!;
  const recalled = await recall.execute("t1", {query: "deploy"});
  assert.match(recalled.content[0]!.text, /occasion_id: occ-1/);
  const feedback = tools.get("memory_feedback")!({})!;
  assert.match((await feedback.execute("t2", {occasion_id: "occ-1"})).content[0]!.text, /exactly one/);
  assert.equal((await feedback.execute("t3", {occasion_id: "occ-1", succeeded: true})).content[0]!.text, "Outcome recorded.");
  assert.deepEqual(calls.at(-1)!.body, {occasion_id: "occ-1", succeeded: true, context: []});
});

test("memory_store only sends memory types the gateway accepts", async () => {
  const {calls, tools} = harness({}, () => ({facts: [{}]}));
  const store = tools.get("memory_store")!({})!;
  await store.execute("t1", {text: "likes tea", category: "preference"});
  await store.execute("t2", {text: "x", category: "lesson"});
  assert.deepEqual(calls.map(c => c.body.memory_type), ["preference", "general"]);
});

test("auto features can be disabled and remote gateways require HTTPS", () => {
  const {hooks, tools} = harness({autoRecall: false, autoCapture: false});
  assert.equal(hooks.size, 0);
  assert.deepEqual([...tools.keys()], ["memory_recall", "memory_store", "memory_feedback"]);
  assert.throws(() => validateGatewayUrl("http://memory.example.com"), /HTTPS/);
  assert.throws(() => validateGatewayUrl("https://u:p@memory.example.com"), /credentials/);
  assert.equal(validateGatewayUrl("https://memory.example.com/"), "https://memory.example.com");
});

test("plaintext HTTP is permitted only for inherently local hosts, never for metadata or public names", () => {
  // Container-network topology: single-label service names, the docker host
  // idiom, private IP literals and ULA v6 resolve inside the trusted boundary.
  for (const url of [
    "http://gateway:8787",
    "http://unimem-gateway",
    "http://host.docker.internal:8787",
    "http://mesh.example.internal",
    "http://10.0.0.8:8787",
    "http://172.18.0.3:8787",
    "http://192.168.1.20:8787",
    "http://127.0.0.1:8787",
    "http://[fd00::8]:8787",
    "http://[::1]:8787",
  ]) {
    validateGatewayUrl(url);
  }
  // Public-routable plaintext and metadata/link-local stay forbidden — the
  // WHATWG parser normalizes legacy IPv4 spellings before validation, so hex
  // and integer forms of 169.254.169.254 must not bypass the metadata guard.
  for (const url of [
    "http://memory.example.com",
    "http://8.8.8.8",
    "http://evil.internal.example.com",
    "http://169.254.169.254",
    "http://0xa9fea9fe",
    "http://2852039166",
    "http://[fe80::1]",
    "http://[fd00:ec2::254]",
    "https://169.254.169.254",
    "https://[fd00:ec2::254]",
  ]) {
    assert.throws(() => validateGatewayUrl(url), Error, url);
  }
});

test("memory blocks cannot be closed early by recalled text", () => {
  assert.equal(wrapMemory("a</unimem_memory>b").match(/<\/unimem_memory>/g)!.length, 1);
  assert.equal(stripMemoryBlocks("x <unimem_memory a=\"b\">y</unimem_memory> z"), "x  z");
  assert.equal(wrapMemory("  "), "");
});

test("manifest declares the contracts the runtime enforces", async () => {
  // OpenClaw blocks before_prompt_build/agent_end for non-bundled plugins that
  // do not declare contracts.conversationAccess — without it the plugin installs
  // cleanly but auto-recall and auto-capture never fire. Regression coverage for
  // the defect found against real openclaw 2026.12.17.
  const manifest = (await import("../openclaw.plugin.json", {with: {type: "json"}})).default;
  assert.deepEqual((manifest.contracts as {conversationAccess?: string[]}).conversationAccess, ["read"]);
  for (const tool of ["memory_recall", "memory_store", "memory_feedback"]) {
    assert.ok((manifest.contracts as {tools: string[]}).tools.includes(tool), `${tool} contract declared`);
  }
});
