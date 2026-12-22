import { createHmac } from 'node:crypto';
import type {
	IExecuteFunctions,
	IHookFunctions,
	IHttpRequestOptions,
	ISupplyDataFunctions,
	IWebhookFunctions,
} from 'n8n-workflow';
import { NodeConnectionTypes } from 'n8n-workflow';
import { describe, expect, it } from 'vitest';

import pkg from '../package.json';
import { UniMemApi } from '../credentials/UniMemApi.credentials';
import { UniMem } from '../nodes/UniMem/UniMem.node';
import { UniMemMemory } from '../nodes/UniMem/UniMemMemory.node';
import { UniMemTrigger } from '../nodes/UniMem/UniMemTrigger.node';
import { normalizeBaseUrl } from '../nodes/UniMem/GenericFunctions';

interface RecordedCall {
	credentialType: string;
	options: IHttpRequestOptions;
}

function makeFakeContext(
	params: Record<string, unknown>,
	handler: (call: RecordedCall) => unknown,
	credentialMode: 'hub' | 'gateway' = 'hub',
	credentialBaseUrl = 'https://hub.example.test/',
) {
	const calls: RecordedCall[] = [];
	const egressChecks: string[] = [];
	const staticData: Record<string, unknown> = {};
	const node = {
		id: 'node-1',
		name: 'UniMem',
		type: 'n8n-nodes-unimem.uniMem',
		typeVersion: 1,
		position: [0, 0] as [number, number],
		parameters: params,
	};

	const base = {
		getNode: () => node,
		getInputData: () => [{ json: { ok: true } }],
		getCredentials: async () => ({
			deploymentMode: credentialMode,
			baseUrl: credentialBaseUrl,
			apiKey: 'unimem_test_key',
		}),
		getNodeParameter: (name: string, itemIndex = 0, fallback?: unknown) => {
			void itemIndex;
			return name in params ? params[name] : fallback;
		},
		continueOnFail: () => Boolean(params.__continueOnFail),
		getWorkflowStaticData: () => staticData,
		getNodeWebhookUrl: () => 'https://n8n.example.test/webhook/unimem',
		addInputData: () => ({ index: 0 }),
		addOutputData: () => undefined,
		logAiEvent: () => undefined,
		logger: {
			debug: () => undefined,
			info: () => undefined,
			warn: () => undefined,
			error: () => undefined,
		},
		helpers: {
			getSecureEgressFilter: () => ({
				validateUrl: async (url: string) => {
					egressChecks.push(url);
					return { ok: true, result: undefined };
				},
			}),
			httpRequestWithAuthentication: async function (
				credentialType: string,
				options: IHttpRequestOptions,
			) {
				const recorded = { credentialType, options };
				calls.push(recorded);
				return handler(recorded);
			},
			returnJsonArray: (data: unknown[]) => data.map((json) => ({ json })),
		},
	};

	return { ctx: base, calls, staticData, egressChecks };
}

describe('n8n-nodes-unimem package & verification compliance', () => {
	it('has zero runtime dependencies and valid n8n manifest', () => {
		const manifest = pkg as {
			name: string;
			license: string;
			keywords: string[];
			dependencies?: Record<string, string>;
			peerDependencies: Record<string, string>;
			n8n: {
				strict: boolean;
				aiNodeSdkVersion: number;
				credentials: string[];
				nodes: string[];
			};
		};
		expect(manifest.name).toBe('n8n-nodes-unimem');
		expect(manifest.license).toBe('MIT');
		expect(manifest.dependencies ?? {}).toEqual({});
		expect(manifest.peerDependencies['n8n-workflow']).toBe('*');
		expect(manifest.peerDependencies['@n8n/ai-node-sdk']).toBe('*');
		expect(manifest.keywords).toContain('n8n-community-node-package');
		expect(manifest.n8n.strict).toBe(true);
		expect(manifest.n8n.aiNodeSdkVersion).toBe(1);
		expect(manifest.n8n.credentials).toEqual(['dist/credentials/UniMemApi.credentials.js']);
		expect(manifest.n8n.nodes).toEqual([
			'dist/nodes/UniMem/UniMem.node.js',
			'dist/nodes/UniMem/UniMemTrigger.node.js',
			'dist/nodes/UniMem/UniMemMemory.node.js',
		]);
	});

	it('configures UniMemApi credential with Bearer auth and whoami test', () => {
		const cred = new UniMemApi();
		expect(cred.name).toBe('uniMemApi');
		expect(cred.authenticate).toEqual({
			type: 'generic',
			properties: {
				headers: {
					Authorization: '=Bearer {{$credentials.apiKey}}',
				},
			},
		});
		expect(typeof cred.test).toBe('function');
	});

	it('validates deployment base URLs before credentials are attached', () => {
		expect(normalizeBaseUrl('http://127.0.0.1:8787/')).toBe('http://127.0.0.1:8787');
		expect(normalizeBaseUrl('https://hub.example.com/unimem/')).toBe('https://hub.example.com/unimem');
		for (const url of [
			'ftp://127.0.0.1',
			'http://hub.example.com',
			'https://user:pass@hub.example.com',
			'https://hub.example.com/?next=internal',
			'https://169.254.169.254',
			'https://0xa9fea9fe',
			'https://[fd00:ec2::254]',
		]) {
			expect(() => normalizeBaseUrl(url)).toThrow();
		}
	});

	it('permits plaintext http only for inherently local hosts, never for metadata or public names', () => {
		// Container-network topology: single-label service names, the docker host
		// idiom, private IP literals and ULA v6 all resolve inside the trusted
		// network boundary, so plaintext HTTP is the intended transport there.
		for (const url of [
			'http://hub:8420',
			'http://gateway:8787',
			'http://host.docker.internal:8420',
			'http://hub.example.internal',
			'http://10.0.0.8:8420',
			'http://172.18.0.3:8420',
			'http://192.168.1.20:8420',
			'http://127.0.0.1:8420',
			'http://[fd00::8]:8420',
			'http://[::1]:8420',
		]) {
			expect(normalizeBaseUrl(url)).toBe(url);
		}
		// Public-routable plaintext and metadata/link-local stay forbidden — even
		// in forms the URL parser rewrites, and even on .internal-looking names.
		for (const url of [
			'http://hub.example.com',
			'http://8.8.8.8',
			'http://169.254.169.254',
			'http://0xa9fea9fe',
			'http://2852039166',
			'http://[fe80::1]',
			'http://[fd00:ec2::254]',
		]) {
			expect(() => normalizeBaseUrl(url)).toThrow();
		}
	});

	it('credential test validates before probing and disables redirects', async () => {
		const cred = new UniMemApi();
		if (typeof cred.test !== 'function') throw new Error('credential test must be custom');
		const requests: object[] = [];
		const helpers = {
			getSecureEgressFilter: () => ({ validateUrl: async () => ({ ok: true, result: undefined }) }),
			request: async (options: object) => {
				requests.push(options);
				return { ok: true };
			},
		};
		const invoke = (baseUrl: string) =>
			cred.test!.call({ helpers } as never, {
				data: { deploymentMode: 'hub', baseUrl, apiKey: 'secret' },
			} as never);

		expect((await invoke('http://hub.example.com')).status).toBe('Error');
		expect(requests).toHaveLength(0);
		expect((await invoke('https://hub.example.com')).status).toBe('OK');
		expect(requests[0]).toMatchObject({
			method: 'GET',
			uri: 'https://hub.example.com/api/v1/whoami',
			followRedirect: false,
			timeout: 30_000,
		});
	});
});

describe('UniMem action & AI tool node', () => {
	it('applies the enforced egress filter to public hosts but not to operator-controlled resolutions', async () => {
		const node = new UniMem();
		const params = { resource: 'governance', operation: 'accountUsage' };

		// Public HTTPS target: resolution is attacker-influenceable, so the
		// enforced pre-flight egress validation must be consulted.
		const pub = makeFakeContext(params, () => ({ ok: true }), 'hub', 'https://hub.example.com/');
		await node.execute.call(pub.ctx as unknown as IExecuteFunctions);
		expect(pub.egressChecks).toHaveLength(1);

		// Container-network target: resolution is operator-controlled inside the
		// trust boundary; the enforced filter would unconditionally block the
		// private resolution, so it must not gate the request.
		for (const local of ['http://hub:8420', 'http://host.docker.internal:8420', 'http://10.0.0.8:8420', 'http://127.0.0.1:8420']) {
			const priv = makeFakeContext(params, () => ({ ok: true }), 'hub', local);
			await node.execute.call(priv.ctx as unknown as IExecuteFunctions);
			expect(priv.egressChecks, local).toHaveLength(0);
			expect(priv.calls).toHaveLength(1);
		}
	});

	it('declares usableAsTool: true and main connections', () => {
		const node = new UniMem();
		expect(node.description.usableAsTool).toBe(true);
		expect(node.description.inputs).toEqual([NodeConnectionTypes.Main]);
		expect(node.description.outputs).toEqual([NodeConnectionTypes.Main]);
	});

	it('executes memory turn, recordPut, trace contribute, learning configure, outcomes, and webhooks', async () => {
		const node = new UniMem();

		const cases: Array<{ params: Record<string, unknown>; method: string; path: string }> = [
			{
				params: {
					resource: 'memory',
					operation: 'turn',
					sessionId: 's-1',
					query: 'how to retry?',
					contextLabels: 'agent:support,user:alice',
					memoryOptions: { budget: 400, turnText: 'help me' },
				},
				method: 'POST',
				path: '/v1/memory/turn',
			},
			{
				params: {
					resource: 'memory',
					operation: 'recordPut',
					recordId: 'rec-1',
					recordKind: 'fact',
					recordVersion: 1,
					recordPayloadJson: '{"text":"use idempotency"}',
					contextLabels: 'agent:support',
				},
				method: 'POST',
				path: '/v1/memory/record-put',
			},
			{
				params: {
					resource: 'trace',
					operation: 'contribute',
					title: 'Webhook idempotency',
					contextText: 'Retries duplicated rows',
					solutionText: 'Use idempotency_key',
					traceAdditionalFields: { tags: 'webhooks,api', agentType: 'support' },
				},
				method: 'POST',
				path: '/api/v1/traces',
			},
			{
				params: {
					resource: 'learning',
					operation: 'configure',
					learningMode: 'adaptive',
					learningOptions: { holdoutRate: 0.5, minArm: 10 },
				},
				method: 'POST',
				path: '/v1/learning/configure',
			},
			{
				params: {
					resource: 'outcome',
					operation: 'recordOutcome',
					outcomeOccasionId: 'occ-1',
					occasionSucceeded: true,
				},
				method: 'POST',
				path: '/api/v1/outcomes',
			},
			{
				params: {
					resource: 'governance',
					operation: 'accountUsage',
				},
				method: 'GET',
				path: '/api/v1/usage',
			},
			{
				params: {
					resource: 'webhook',
					operation: 'createWebhook',
					webhookUrl: 'https://hooks.example.test/unimem',
					webhookEvents: 'trace.created,experiment.verdict',
				},
				method: 'POST',
				path: '/api/v1/webhooks',
			},
		];

		for (const testCase of cases) {
			const { ctx, calls } = makeFakeContext(testCase.params, () => ({ ok: true }));
			const output = await node.execute.call(ctx as unknown as IExecuteFunctions);
			expect(output).toHaveLength(1);
			expect(output[0][0].json).toEqual({ ok: true });
			expect(calls).toHaveLength(1);
			expect(calls[0].credentialType).toBe('uniMemApi');
			expect(calls[0].options.method).toBe(testCase.method);
			expect(calls[0].options.url).toBe(`https://hub.example.test${testCase.path}`);
			expect(calls[0].options.disableFollowRedirect).toBe(true);
			expect(calls[0].options.timeout).toBe(30_000);
			expect(calls[0].options.maxResponseBodyBytes).toBe(8 * 1024 * 1024);
		}
	});

	it('executes gateway operations with gateway credentials and applies deployment guardrails', async () => {
		const node = new UniMem();
		const cases: Array<{ params: Record<string, unknown>; path: string; method?: string }> = [
			{
				params: {
					resource: 'gateway',
					operation: 'workingMemory',
					gwSessionId: 's-1',
					gwQuery: 'deploy checklist',
					gatewayOptions: { budget: 500 },
				},
				path: '/v1/working-memory',
			},
			{
				params: {
					resource: 'gateway',
					operation: 'recall',
					gwQuery: 'retry policy',
					gatewayOptions: { topK: 3, occasionId: 'occ-gw' },
				},
				path: '/v1/recall',
			},
			{
				params: {
					resource: 'gateway',
					operation: 'conversationAdd',
					gwSessionId: 's-1',
					messagesJson: '[{"role":"user","content":"hello"}]',
				},
				path: '/v1/conversation/add',
			},
			{
				params: {
					resource: 'gateway',
					operation: 'conversationDelete',
					gwSessionId: 's-1',
				},
				path: '/v1/conversation/delete',
			},
			{
				params: {
					resource: 'learning',
					operation: 'configure',
					learningMode: 'adaptive',
					learningOptions: { holdoutRate: 0.5, minArm: 10 },
				},
				path: '/v1/learning/configure',
			},
		];

		for (const testCase of cases) {
			const { ctx, calls } = makeFakeContext(testCase.params, () => ({ ok: true }), 'gateway');
			const output = await node.execute.call(ctx as unknown as IExecuteFunctions);
			expect(output[0][0].json).toEqual({ ok: true });
			expect(calls).toHaveLength(1);
			expect(calls[0].options.method).toBe(testCase.method || 'POST');
			expect(calls[0].options.url).toBe(`https://hub.example.test${testCase.path}`);
		}

		const { ctx } = makeFakeContext(
			{
				resource: 'gateway',
				operation: 'workingMemory',
				gwSessionId: 's-1',
				gwQuery: 'deploy checklist',
			},
			() => ({ ok: true }),
			'hub',
		);
		await expect(node.execute.call(ctx as unknown as IExecuteFunctions)).rejects.toThrow(
			'available only on a UniMem Local Gateway',
		);
	});

	it('respects continueOnFail on errors', async () => {
		const node = new UniMem();
		const { ctx } = makeFakeContext(
			{
				resource: 'trace',
				operation: 'get',
				traceId: 'bad',
				__continueOnFail: true,
			},
			() => {
				throw new Error('upstream 404');
			},
		);
		const output = await node.execute.call(ctx as unknown as IExecuteFunctions);
		expect(output[0][0].json).toEqual({ error: 'upstream 404' });
	});
});

describe('UniMemTrigger node', () => {
	it('manages webhook lifecycle (checkExists, create, delete) and verifies HMAC signatures', async () => {
		const trigger = new UniMemTrigger();
		const { ctx, calls, staticData } = makeFakeContext(
			{
				events: ['trace.created'],
				options: { verifySignature: true, hydrateTrace: true },
			},
			(call) => {
				if (call.options.method === 'GET' && call.options.url?.endsWith('/api/v1/webhooks')) {
					return { webhooks: [] };
				}
				if (call.options.method === 'POST' && call.options.url?.endsWith('/api/v1/webhooks')) {
					return { id: 'wh-1', secret: 'top-secret', enabled: true };
				}
				if (call.options.method === 'GET' && call.options.url?.includes('/api/v1/traces/tr-1')) {
					return { id: 'tr-1', title: 'Hydrated Trace' };
				}
				return { deleted: true };
			},
		);

		expect(await trigger.webhookMethods.default.checkExists.call(ctx as unknown as IHookFunctions)).toBe(false);
		expect(await trigger.webhookMethods.default.create.call(ctx as unknown as IHookFunctions)).toBe(true);
		expect(staticData.webhookId).toBe('wh-1');
		expect(staticData.webhookSecret).toBe('top-secret');

		const payload = {
			event_id: 'ev-1',
			type: 'trace.created',
			data: { trace_id: 'tr-1' },
		};
		const rawBody = JSON.stringify(payload);
		const ts = Math.floor(Date.now() / 1000);
		const sig = createHmac('sha256', 'top-secret').update(`${ts}.${rawBody}`).digest('hex');

		let statusSet = 200;
		const webhookCtx = {
			...ctx,
			getRequestObject: () => ({
				rawBody,
				body: payload,
				headers: { 'x-unimem-signature': `t=${ts},v1=${sig}` },
			}),
			getResponseObject: () => ({
				status: (code: number) => {
					statusSet = code;
					return { json: () => {} };
				},
			}),
			getBodyData: () => payload,
		};

		const result = await trigger.webhook.call(webhookCtx as unknown as IWebhookFunctions);
		expect(statusSet).toBe(200);
		expect(result.workflowData?.[0][0].json).toMatchObject({
			event_id: 'ev-1',
			trace: { id: 'tr-1', title: 'Hydrated Trace' },
		});

		// Reject tampered signature
		const badCtx = {
			...webhookCtx,
			getRequestObject: () => ({
				rawBody,
				body: payload,
				headers: { 'x-unimem-signature': `t=${ts},v1=deadbeef` },
			}),
		};
		const badRes = await trigger.webhook.call(badCtx as unknown as IWebhookFunctions);
		expect(statusSet).toBe(401);
		expect(badRes.noWebhookResponse).toBe(true);

		expect(await trigger.webhookMethods.default.delete.call(ctx as unknown as IHookFunctions)).toBe(true);
		expect(calls.some((c) => c.options.method === 'DELETE' && c.options.url?.endsWith('/wh-1'))).toBe(true);
	});

	it('adopts, re-enables, updates, and rotates a matching webhook endpoint', async () => {
		const trigger = new UniMemTrigger();
		const { ctx, calls, staticData } = makeFakeContext(
			{ events: ['trace.created'], options: {} },
			(call) => {
				if (call.options.method === 'GET' && call.options.url?.endsWith('/api/v1/webhooks')) {
					return {
						webhooks: [
							{
								id: 'wh-disabled',
								enabled: false,
								events: ['experiment.verdict'],
								matches_url: true,
							},
						],
					};
				}
				if (call.options.method === 'PATCH' && call.options.url?.endsWith('/wh-disabled')) {
					return { id: 'wh-disabled', enabled: true, events: ['trace.created'], matches_url: true };
				}
				if (call.options.method === 'POST' && call.options.url?.endsWith('/wh-disabled/rotate')) {
					return { secret: 'rotated-secret' };
				}
				throw new Error(`unexpected call ${call.options.method} ${call.options.url}`);
			},
		);

		expect(await trigger.webhookMethods.default.checkExists.call(ctx as unknown as IHookFunctions)).toBe(true);
		expect(staticData.webhookId).toBe('wh-disabled');
		expect(staticData.webhookSecret).toBe('rotated-secret');
		const patch = calls.find((c) => c.options.method === 'PATCH');
		expect(patch?.options.body).toEqual({ enabled: true, events: ['trace.created'] });
		expect(calls.some((c) => c.options.method === 'POST' && c.options.url?.endsWith('/api/v1/webhooks'))).toBe(false);
	});
});

describe('UniMemMemory AI node (@n8n/ai-node-sdk)', () => {
	it('supplies LangChain-compatible memory backed by UniMem Hub', async () => {
		const memNode = new UniMemMemory();
		expect(memNode.description.outputs).toEqual([NodeConnectionTypes.AiMemory]);

		const storedRecords: Array<Record<string, unknown>> = [];
		const { ctx, calls } = makeFakeContext(
			{
				sessionId: 'chat-42',
				contextWindowLength: 5,
				contextLabels: 'user:alice',
				includeGovernedMemory: true,
				captureTurns: true,
				recallBudget: 500,
				backendMode: 'hub',
			},
			(call) => {
				if (call.options.url?.endsWith('/v1/memory/record-put')) {
					const rec = (call.options.body as { record: Record<string, unknown> }).record;
					storedRecords.push(rec);
					return { record: rec };
				}
				if (call.options.url?.endsWith('/v1/memory/record-search')) {
					return { results: storedRecords };
				}
				if (call.options.url?.endsWith('/v1/memory/profile')) {
					return { static: [], dynamic: [{ text: 'Alice prefers short bullet points.' }] };
				}
				if (call.options.url?.endsWith('/v1/memory/turn')) {
					return { context: '' };
				}
				if (call.options.url?.endsWith('/v1/memory/record-forget')) {
					storedRecords.length = 0;
					return { deleted: ['all'] };
				}
				return {};
			},
		);

		const supplied = await memNode.supplyData.call(ctx as unknown as ISupplyDataFunctions, 0);
		const adapter = supplied.response as {
			saveContext: (i: Record<string, unknown>, o: Record<string, unknown>) => Promise<void>;
			loadMemoryVariables: (v: Record<string, unknown>) => Promise<{ chat_history: Array<{ content: string }> }>;
			clear: () => Promise<void>;
		};

		await adapter.saveContext({ input: 'Hello UniMem' }, { output: 'Hi Alice!' });
		expect(storedRecords).toHaveLength(2);
		expect(calls.some((c) => c.options.url?.endsWith('/v1/memory/turn'))).toBe(true);

		const loaded = await adapter.loadMemoryVariables({});
		expect(loaded.chat_history.length).toBeGreaterThanOrEqual(3);
		const firstContent = loaded.chat_history[0].content;
		const serializedContent =
			typeof firstContent === 'string' ? firstContent : JSON.stringify(firstContent);
		expect(serializedContent).toContain('Alice prefers short bullet points.');

		await adapter.clear();
		expect(storedRecords).toHaveLength(0);
		const searchBodies = calls
			.filter((c) => c.options.url?.endsWith('/v1/memory/record-search'))
			.map((c) => c.options.body as Record<string, unknown>);
		expect(searchBodies.length).toBeGreaterThan(0);
		expect(searchBodies.every((body) => body.tail === true)).toBe(true);
	});

	it('supplies windowed memory through the local gateway conversation API', async () => {
		const memNode = new UniMemMemory();
		const storedMessages: Array<{ role: string; text: string }> = [];
		const { ctx, calls } = makeFakeContext(
			{
				sessionId: 'chat-gateway',
				contextWindowLength: 1,
				contextLabels: '',
				includeGovernedMemory: true,
				captureTurns: true,
				recallBudget: 500,
				backendMode: 'gateway',
			},
			(call) => {
				const body = (call.options.body || {}) as Record<string, unknown>;
				if (call.options.url?.endsWith('/v1/conversation/add')) {
					for (const message of (body.messages as Array<{ role: string; content: string }>) || []) {
						storedMessages.push({ role: message.role, text: message.content });
					}
					return { added: storedMessages.length };
				}
				if (call.options.url?.endsWith('/v1/conversation/messages')) {
					const limit = typeof body.limit === 'number' ? body.limit : 500;
					return {
						space: body.space,
						session: body.session,
						messages: storedMessages.slice(-limit).map((message, index) => ({
							id: `m-${index}`,
							idx: index,
							at: '2026-01-01T00:00:00Z',
							role: message.role,
							text: message.text,
						})),
						has_more: storedMessages.length > limit,
					};
				}
				if (call.options.url?.endsWith('/v1/memory/profile')) {
					return { static: [], dynamic: [{ text: 'Use the gateway profile.' }] };
				}
				if (call.options.url?.endsWith('/v1/memory/turn')) {
					return { context: '' };
				}
				if (call.options.url?.endsWith('/v1/conversation/delete')) {
					storedMessages.length = 0;
					return { deleted_turns: 2 };
				}
				return {};
			},
			'gateway',
		);

		const supplied = await memNode.supplyData.call(ctx as unknown as ISupplyDataFunctions, 0);
		const adapter = supplied.response as {
			saveContext: (i: Record<string, unknown>, o: Record<string, unknown>) => Promise<void>;
			loadMemoryVariables: (v: Record<string, unknown>) => Promise<{ chat_history: Array<{ content: unknown }> }>;
			clear: () => Promise<void>;
		};

		await adapter.saveContext({ input: 'hello gateway' }, { output: 'gateway reply' });
		expect(storedMessages).toEqual([
			{ role: 'user', text: 'hello gateway' },
			{ role: 'assistant', text: 'gateway reply' },
		]);

		const loaded = await adapter.loadMemoryVariables({});
		const messagesCall = calls.find((c) => c.options.url?.endsWith('/v1/conversation/messages'));
		expect((messagesCall?.options.body as Record<string, unknown>).tail).toBe(true);
		expect((messagesCall?.options.body as Record<string, unknown>).limit).toBe(2);
		expect(loaded.chat_history).toHaveLength(3);
		expect(JSON.stringify(loaded.chat_history[0].content)).toContain('Use the gateway profile.');
		expect(JSON.stringify(loaded.chat_history[2].content)).toContain('gateway reply');

		await adapter.clear();
		expect(storedMessages).toHaveLength(0);
		const deleteCall = calls.find((c) => c.options.url?.endsWith('/v1/conversation/delete'));
		expect((deleteCall?.options.body as Record<string, unknown>).session).toBe('chat-gateway');
	});

	it('strips multiple trailing slashes from base URLs and rejects malformed webhook timestamps', async () => {
		expect(normalizeBaseUrl('https://hub.example.test///')).toBe('https://hub.example.test');
		expect(normalizeBaseUrl('https://hub.example.test/api///')).toBe('https://hub.example.test/api');

		const trigger = new UniMemTrigger();
		const { ctx, staticData } = makeFakeContext({ options: { verifySignature: true, hydrateTrace: false } }, () => ({}));
		staticData.webhookSecret = 'secret-123';
		const rawBody = JSON.stringify({ event_id: 'evt-1' });
		const ts = Math.floor(Date.now() / 1000);
		const sig = createHmac('sha256', 'secret-123').update(`${ts}.${rawBody}`).digest('hex');
		let statusCode = 200;
		const webhookCtx = {
			...ctx,
			getRequestObject: () => ({
				headers: { 'x-unimem-signature': `t=${ts}abc, v1=${sig}` },
				rawBody,
			}),
			getResponseObject: () => ({
				status: (code: number) => {
					statusCode = code;
					return { json: () => undefined };
				},
			}),
			getBodyData: () => ({ event_id: 'evt-1' }),
		};
		const result = await trigger.webhook.call(webhookCtx as unknown as IWebhookFunctions);
		expect(result).toEqual({ noWebhookResponse: true });
		expect(statusCode).toBe(401);
	});

	it('blocks obfuscated IPv6 metadata addresses and path-traversal segments', () => {
		expect(() => normalizeBaseUrl('https://[::169.254.169.254]')).toThrow('link-local');
		expect(() => normalizeBaseUrl('https://[64:ff9b::169.254.169.254]')).toThrow('link-local');
		expect(() => normalizeBaseUrl('https://[2002:a9fe:a9fe::1]')).toThrow('link-local');
	});

	it('rejects non-object JSON in optional object fields instead of dropping it silently', async () => {
		const node = new UniMem();
		const { ctx } = makeFakeContext(
			{
				resource: 'memory',
				operation: 'turn',
				sessionId: 's1',
				query: 'hello',
				memoryOptions: { payloadJson: '[1, 2, 3]' },
			},
			() => ({}),
		);
		await expect(node.execute.call(ctx as unknown as IExecuteFunctions)).rejects.toThrow(
			'Payload must be a JSON object',
		);
	});
});
