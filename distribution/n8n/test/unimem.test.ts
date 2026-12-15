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

interface RecordedCall {
	credentialType: string;
	options: IHttpRequestOptions;
}

function makeFakeContext(params: Record<string, unknown>, handler: (call: RecordedCall) => unknown) {
	const calls: RecordedCall[] = [];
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
			deploymentMode: 'hub',
			baseUrl: 'https://hub.example.test/',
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

	return { ctx: base, calls, staticData };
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
		expect(cred.test.request.method).toBe('GET');
	});
});

describe('UniMem action & AI tool node', () => {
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
					resource: 'gateway',
					operation: 'workingMemory',
					gwSessionId: 's-1',
					gwQuery: 'deploy checklist',
				},
				method: 'POST',
				path: '/v1/working-memory',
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
		}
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
	});
});
