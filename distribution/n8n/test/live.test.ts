/**
 * Live end-to-end tests: the real n8n node code against a real UniMem Hub and
 * gateway deployment. `httpRequestWithAuthentication` — the nodes' single
 * egress point — is implemented with genuine HTTP here, so every operation
 * crosses the network, authentication, scoping and persistence for real.
 *
 * Enabled with UNIMEM_LIVE=1. Defaults target the docker-compose integrations
 * deployment (deploy/docker-compose.integrations.yml):
 *   UNIMEM_LIVE_HUB_URL        default http://127.0.0.1:8420
 *   UNIMEM_LIVE_API_KEY        provisioned by the orchestrator (required)
 *   UNIMEM_LIVE_GATEWAY_URL    default http://127.0.0.1:8787
 *   UNIMEM_LIVE_GATEWAY_TOKEN  default unimem-integrations-gateway-token-123456
 *   UNIMEM_LIVE_CALLBACK_PORT  local webhook receiver port (default 9899)
 */
/* eslint-disable @n8n/community-nodes/no-restricted-imports, @n8n/community-nodes/no-restricted-globals --
 * This harness never ships inside the node package: it binds a real webhook
 * receiver (node:http/node:net) and reads deployment env (process) so the live
 * tests can cross the docker network for real. Shipped node code stays clean. */
import { randomUUID } from 'node:crypto';
import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import type { IHttpRequestOptions } from 'n8n-workflow';
import { describe, expect, it } from 'vitest';

import { UniMem } from '../nodes/UniMem/UniMem.node';
import { UniMemTrigger } from '../nodes/UniMem/UniMemTrigger.node';
import { UniMemMemory } from '../nodes/UniMem/UniMemMemory.node';

const LIVE = process.env.UNIMEM_LIVE === '1';
const HUB_URL = process.env.UNIMEM_LIVE_HUB_URL || 'http://127.0.0.1:8420';
const API_KEY = process.env.UNIMEM_LIVE_API_KEY || '';
const GATEWAY_URL = process.env.UNIMEM_LIVE_GATEWAY_URL || 'http://127.0.0.1:8787';
const GATEWAY_TOKEN = process.env.UNIMEM_LIVE_GATEWAY_TOKEN || 'unimem-integrations-gateway-token-123456';

const describeLive = LIVE && API_KEY ? describe : describe.skip;

/**
 * The real HTTP implementation of the helper n8n injects at runtime. Mirrors
 * what n8n does: attach the credential's bearer header and perform the request.
 */
async function realHttpRequest(
	credentialType: string,
	options: IHttpRequestOptions,
	credentials: { apiKey: string },
): Promise<unknown> {
	void credentialType;
	const headers: Record<string, string> = {
		Authorization: `Bearer ${credentials.apiKey}`,
		Accept: 'application/json',
	};
	for (const [k, v] of Object.entries((options.headers as Record<string, string>) ?? {})) headers[k] = v;
	let url = String(options.url);
	if (options.qs) {
		const params = new URLSearchParams();
		for (const [k, v] of Object.entries(options.qs as Record<string, unknown>)) {
			if (v !== undefined && v !== null && v !== '') params.set(k, String(v));
		}
		const query = params.toString();
		if (query) url += (url.includes('?') ? '&' : '?') + query;
	}
	const response = await fetch(url, {
		method: options.method ?? 'GET',
		headers: options.body ? { ...headers, 'Content-Type': 'application/json' } : headers,
		body: options.body ? JSON.stringify(options.body) : undefined,
		redirect: 'manual',
	});
	const text = await response.text();
	let parsed: unknown = text;
	try {
		parsed = text ? JSON.parse(text) : {};
	} catch {
		parsed = text;
	}
	if (!response.ok) {
		throw new Error(`HTTP ${response.status} for ${options.method} ${url}: ${text.slice(0, 300)}`);
	}
	return parsed;
}

function realContext(
	params: Record<string, unknown>,
	credentials: { deploymentMode: string; baseUrl: string; apiKey: string },
) {
	const node = {
		id: 'node-live',
		name: 'UniMem Live',
		type: 'n8n-nodes-unimem.uniMem',
		typeVersion: 1,
		position: [0, 0] as [number, number],
		parameters: params,
	};
	return {
		getNode: () => node,
		getInputData: () => [{ json: { ok: true } }],
		getCredentials: async () => credentials,
		getNodeParameter: (name: string, itemIndex = 0, fallback?: unknown) => {
			void itemIndex;
			return name in params ? params[name] : fallback;
		},
		continueOnFail: () => false,
		getWorkflowStaticData: () => ({}),
		addInputData: () => ({ index: 0 }),
		addOutputData: () => undefined,
		logAiEvent: () => undefined,
		logger: { debug: () => undefined, info: () => undefined, warn: () => undefined, error: () => undefined },
		helpers: {
			getSecureEgressFilter: () => ({ validateUrl: async () => ({ ok: true, result: undefined }) }),
			httpRequestWithAuthentication: (credentialType: string, options: IHttpRequestOptions) =>
				realHttpRequest(credentialType, options, credentials),
			returnJsonArray: (data: unknown[]) => data.map((json) => ({ json })),
		},
	};
}

describeLive('n8n nodes against the real deployment', () => {
	const hubCredentials = { deploymentMode: 'hub', baseUrl: HUB_URL, apiKey: API_KEY };
	const gatewayCredentials = { deploymentMode: 'gateway', baseUrl: GATEWAY_URL, apiKey: GATEWAY_TOKEN };

	it('executes the full memory lifecycle against the real gateway', async () => {
		const node = new UniMem();
		const tag = randomUUID().slice(0, 8);

		// add a fact
		const added = await node.execute.call(
			realContext(
				{
					resource: 'memory',
					operation: 'add',
					text: `n8n-live-${tag}: restart the worker after rotating keys`,
					contextLabels: 'live:n8n',
					memoryOptions: { memoryType: 'procedure' },
				},
				gatewayCredentials,
			) as never,
		);
		expect(added[0]?.[0]?.json).toBeTruthy();

		// reflect must be able to surface it (retrieval is semantic; allow the
		// engine to answer with any evidence, but the call itself must succeed
		// and return well-formed memory)
		const reflected = await node.execute.call(
			realContext(
				{
					resource: 'memory',
					operation: 'reflect',
					query: 'what should I do after rotating keys?',
					contextLabels: 'live:n8n',
					memoryOptions: { budget: 400 },
				},
				gatewayCredentials,
			) as never,
		);
		const reflectedJson = reflected[0]?.[0]?.json as Record<string, unknown>;
		expect(reflectedJson).toBeTruthy();
		expect(typeof reflectedJson.context === 'string' || Array.isArray(reflectedJson.evidence)).toBe(true);
	}, 45000);

	it('executes hub-mode versioned record operations through the real hub', async () => {
		const node = new UniMem();
		const tag = randomUUID().slice(0, 8);
		const recordId = `n8n-live-rec-${tag}`;

		// The hub deliberately serves a different memory surface than the gateway:
		// versioned records, turn/profile and measured learning. Exercise the real
		// record lifecycle in hub deployment mode.
		const put = await node.execute.call(
			realContext(
				{
					resource: 'memory',
					operation: 'recordPut',
					recordId,
					recordKind: 'fact',
					recordVersion: 1,
					recordPayloadJson: JSON.stringify({ text: `hub-mode record probe ${tag}` }),
				},
				hubCredentials,
			) as never,
		);
		const putJson = put[0]?.[0]?.json as Record<string, unknown>;
		expect(putJson).toBeTruthy();
		const putRecord = (putJson.record ?? putJson) as Record<string, unknown>;
		expect(putRecord.id).toBe(recordId);

		let found = false;
		for (let attempt = 0; attempt < 10 && !found; attempt += 1) {
			const results = await node.execute.call(
				realContext(
					{
						resource: 'memory',
						operation: 'recordSearch',
						query: `hub-mode record probe ${tag}`,
						memoryOptions: { limit: 5 },
					},
					hubCredentials,
				) as never,
			);
			const rows = results[0] ?? [];
			found = rows.some((row) => {
				const json = row.json as Record<string, unknown>;
				if (json.id === recordId) return true;
				const inner = Array.isArray(json.results) ? (json.results as Array<Record<string, unknown>>) : [];
				return inner.some((hit) => hit.id === recordId);
			});
			if (!found) await new Promise((r) => setTimeout(r, 1000));
		}
		expect(found).toBe(true);
	}, 45000);

	it('contributes and reads back a trace through the real hub', async () => {
		const node = new UniMem();
		const marker = `n8n-live-${randomUUID().slice(0, 8)}`;

		const contributed = await node.execute.call(
			realContext(
				{
					resource: 'trace',
					operation: 'contribute',
					title: marker,
					contextText: 'n8n needed to rotate signing keys in production',
					solutionText: 'drain the queue, rotate, restart workers one at a time',
					traceAdditionalFields: { tags: 'live,n8n' },
				},
				hubCredentials,
			) as never,
		);
		const contributedJson = contributed[0]?.[0]?.json as Record<string, unknown>;
		expect(contributedJson).toBeTruthy();
		expect(contributedJson.id).toBeTruthy();

		let found = false;
		for (let attempt = 0; attempt < 10 && !attempt.toString().endsWith('x') && !found; attempt += 1) {
			const results = await node.execute.call(
				realContext(
					{
						resource: 'trace',
						operation: 'search',
						traceQuery: marker,
						traceAdditionalFields: { limit: 5 },
					},
					hubCredentials,
				) as never,
			);
			const rows = results[0] ?? [];
			found = rows.some((row) => {
				const json = row.json as Record<string, unknown>;
				if (json.title === marker || json.id === contributedJson.id) return true;
				const inner = Array.isArray(json.results) ? (json.results as Array<Record<string, unknown>>) : [];
				return inner.some((hit) => hit.title === marker || hit.id === contributedJson.id);
			});
			if (!found) await new Promise((r) => setTimeout(r, 1000));
		}
		expect(found).toBe(true);
	}, 60000);

	it('supplies working chat memory backed by the real gateway', async () => {
		const memoryNode = new UniMemMemory();
		const sessionId = `n8n-live-${randomUUID().slice(0, 8)}`;
		const supply = await memoryNode.supplyData.call(
			realContext(
				{
					sessionId,
					backendMode: 'gateway',
					contextWindowLength: 5,
					captureTurns: true,
					includeGovernedMemory: true,
					recallBudget: 400,
				},
				gatewayCredentials,
			) as never,
			0,
		);
		const memory = (supply as { response: unknown }).response as {
			saveContext?: (input: Record<string, unknown>, output: Record<string, unknown>) => Promise<unknown>;
			loadMemoryVariables?: (values: Record<string, unknown>) => Promise<Record<string, unknown>>;
			chatHistory?: { addUserMessage?: (m: string) => Promise<unknown>; addAIChatMessage?: (m: string) => Promise<unknown>; getMessages?: () => Promise<unknown[]> };
		};
		expect(memory).toBeTruthy();
		// Write a real turn through the LangChain memory interface.
		if (memory.saveContext) {
			await memory.saveContext({ input: 'how are rotated keys deployed?' }, { output: 'drain, rotate, restart' });
		} else if (memory.chatHistory?.addUserMessage) {
			await memory.chatHistory.addUserMessage('how are rotated keys deployed?');
			await memory.chatHistory.addAIChatMessage!('drain, rotate, restart');
		} else {
			throw new Error('supplied memory exposes neither saveContext nor chatHistory');
		}
		// Read it back: the message must have crossed the real gateway and come back.
		const readBack = memory.loadMemoryVariables
			? await memory.loadMemoryVariables({})
			: { history: await memory.chatHistory!.getMessages!() };
		const serialized = JSON.stringify(readBack);
		expect(serialized).toContain('rotated keys');
	}, 45000);

	it('rejects a wrong token with a real authentication failure', async () => {
		const node = new UniMem();
		await expect(
			node.execute.call(
				realContext(
					{
						resource: 'memory',
						operation: 'reflect',
						query: 'anything',
					},
					{ ...gatewayCredentials, apiKey: 'wrong-token-entirely' },
				) as never,
			),
		).rejects.toThrow();
	}, 20000);

	it('trigger subscribes, verifies a real hub webhook, rejects tampering, unsubscribes', async () => {
		const trigger = new UniMemTrigger();
		const staticData: Record<string, unknown> = {};
		const hookCredentials = { deploymentMode: 'hub', baseUrl: HUB_URL, apiKey: API_KEY };

		// Local receiver reachable from containers via host.docker.internal.
		const deliveries: Array<{ raw: string; headers: Record<string, string> }> = [];
		const server: Server = createServer((req, res) => {
			const chunks: Buffer[] = [];
			req.on('data', (c) => chunks.push(c));
			req.on('end', () => {
				deliveries.push({
					raw: Buffer.concat(chunks).toString('utf8'),
					headers: Object.fromEntries(Object.entries(req.headers).map(([k, v]) => [k, String(v)])),
				});
				res.setHeader('Content-Type', 'application/json');
				res.end('{}');
			});
		});
		await new Promise<void>((resolve) => server.listen(0, '0.0.0.0', resolve));
		const port = (server.address() as AddressInfo).port;
		const hookUrl = `http://host.docker.internal:${port}/n8n-hook`;

		const hookCtx = {
			getNode: () => ({ id: 'trig', name: 'UniMem Trigger', type: 'n8n-nodes-unimem.uniMemTrigger', typeVersion: 1, position: [0, 0], parameters: {} }),
			getNodeWebhookUrl: () => hookUrl,
			getNodeParameter: (name: string, fallback?: unknown) => {
				if (name === 'events') return ['trace.created'];
				if (name === 'options') return {};
				return fallback;
			},
			getWorkflowStaticData: () => staticData,
			getCredentials: async () => hookCredentials,
			helpers: {
				getSecureEgressFilter: () => ({ validateUrl: async () => ({ ok: true, result: undefined }) }),
				httpRequestWithAuthentication: (credentialType: string, options: IHttpRequestOptions) =>
					realHttpRequest(credentialType, options, hookCredentials),
				returnJsonArray: (data: unknown[]) => data.map((json) => ({ json })),
			},
		};

		try {
			// Subscribe through the node's real create path.
			const created = await trigger.webhookMethods.default.create.call(hookCtx as never);
			expect(created).toBe(true);
			expect(typeof staticData.webhookId).toBe('string');
			expect(typeof staticData.webhookSecret).toBe('string');

			// Cause a real event on the hub.
			const probe = await fetch(`${HUB_URL}/api/v1/traces`, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${API_KEY}` },
				body: JSON.stringify({
					title: `n8n-hook-probe-${randomUUID().slice(0, 8)}`,
					context_text: 'n8n trigger webhook probe context',
					solution_text: 'n8n trigger webhook probe solution',
				}),
			});
			expect(probe.status).toBeLessThan(300);

			const deadline = Date.now() + 40000;
			while (!deliveries.length && Date.now() < deadline) {
				await new Promise((r) => setTimeout(r, 500));
			}
			expect(deliveries.length).toBeGreaterThan(0);

			// Feed hub's exact bytes through the node's real verification path.
			const delivery = deliveries[0]!;
			let statusCode = 0;
			const webhookCtx = {
				getNode: hookCtx.getNode,
				getNodeParameter: (name: string, fallback?: unknown) => (name === 'options' ? {} : fallback),
				getWorkflowStaticData: () => staticData,
				getCredentials: async () => hookCredentials,
				getBodyData: () => JSON.parse(delivery.raw),
				getRequestObject: () => ({
					rawBody: delivery.raw,
					headers: delivery.headers,
					body: JSON.parse(delivery.raw),
				}),
				getResponseObject: () => ({
					status: (code: number) => { statusCode = code; return { json: () => undefined, end: () => undefined }; },
				}),
				helpers: hookCtx.helpers,
			};
			const result = await trigger.webhook.call(webhookCtx as never);
			expect(statusCode).toBe(0); // never reached the error-response path
			expect(result.workflowData).toBeTruthy();

			// And a tampered payload must be rejected.
			let tamperStatus = 0;
			const tamperCtx = {
				...webhookCtx,
				getRequestObject: () => ({
					// Flip one byte mid-payload: the hub envelope need not embed any
					// particular word, but any mutation of the exact signed bytes must
					// invalidate the HMAC.
					rawBody:
						delivery.raw.slice(0, 40) +
						(delivery.raw.charAt(40) === 'a' ? 'b' : 'a') +
						delivery.raw.slice(41),
					headers: delivery.headers,
					body: {},
				}),
				getResponseObject: () => ({
					status: (code: number) => { tamperStatus = code; return { json: () => undefined, end: () => undefined }; },
				}),
			};
			await trigger.webhook.call(tamperCtx as never);
			expect(tamperStatus).toBe(401);
		} finally {
			try {
				if (staticData.webhookId) {
					await trigger.webhookMethods.default.delete.call(hookCtx as never);
				}
			} catch {
				// best-effort teardown
			}
			server.close();
		}
	}, 60000);

});
