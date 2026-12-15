import { createHmac, timingSafeEqual } from 'node:crypto';
import type {
	IDataObject,
	IHookFunctions,
	INodeType,
	INodeTypeDescription,
	IWebhookFunctions,
	IWebhookResponseData,
	JsonObject,
} from 'n8n-workflow';
import { NodeApiError, NodeConnectionTypes } from 'n8n-workflow';

import { uniMemRequest } from './GenericFunctions';

const REPLAY_TOLERANCE_SECONDS = 300;

function verifyUniMemSignature(secret: string, header: string, rawBody: string): boolean {
	if (!secret || !header) {
		return false;
	}
	const parts: Record<string, string> = {};
	for (const piece of header.split(',')) {
		const idx = piece.indexOf('=');
		if (idx > 0) {
			parts[piece.slice(0, idx).trim()] = piece.slice(idx + 1).trim();
		}
	}
	const timestamp = Number.parseInt(parts.t ?? '', 10);
	const signature = parts.v1 ?? '';
	if (!Number.isFinite(timestamp) || !signature) {
		return false;
	}
	const nowSeconds = Math.floor(Date.now() / 1000);
	if (Math.abs(nowSeconds - timestamp) > REPLAY_TOLERANCE_SECONDS) {
		return false;
	}
	const expected = createHmac('sha256', secret).update(`${timestamp}.${rawBody}`).digest('hex');
	const actualBuf = Buffer.from(signature, 'utf8');
	const expectedBuf = Buffer.from(expected, 'utf8');
	if (actualBuf.length !== expectedBuf.length) {
		return false;
	}
	return timingSafeEqual(actualBuf, expectedBuf);
}

export class UniMemTrigger implements INodeType {
	description: INodeTypeDescription = {
		displayName: 'UniMem Trigger',
		name: 'uniMemTrigger',
		icon: { light: 'file:unimem.svg', dark: 'file:unimem.dark.svg' },
		group: ['trigger'],
		version: [1],
		subtitle: '={{$parameter["events"].join(", ") || "All events"}}',
		description: 'Starts the workflow when UniMem Hub emits a signed webhook event',
		defaults: {
			name: 'UniMem Trigger',
		},
		inputs: [],
		outputs: [NodeConnectionTypes.Main],
		credentials: [
			{
				name: 'uniMemApi',
				required: true,
			},
		],
		webhooks: [
			{
				name: 'default',
				httpMethod: 'POST',
				responseMode: 'onReceived',
				path: 'webhook',
			},
		],
		properties: [
			{
				displayName: 'Events',
				name: 'events',
				type: 'multiOptions',
				options: [
					{ name: 'Alert Triggered', value: 'alert.triggered' },
					{ name: 'Experiment Started', value: 'experiment.started' },
					{ name: 'Experiment Stopped', value: 'experiment.stopped' },
					{ name: 'Experiment Verdict', value: 'experiment.verdict' },
					{ name: 'Legal Hold Placed', value: 'legal_hold.placed' },
					{ name: 'Legal Hold Released', value: 'legal_hold.released' },
					{ name: 'Report Generated', value: 'report.generated' },
					{ name: 'Retention Purged', value: 'retention.purged' },
					{ name: 'Trace Created', value: 'trace.created' },
					{ name: 'Trace Deleted', value: 'trace.deleted' },
					{ name: 'Trace Quarantined', value: 'trace.quarantined' },
					{ name: 'Usage Limit Reached', value: 'usage.limit_reached' },
					{ name: 'User Privileged Role Granted', value: 'user.privileged_role_granted' },
				],
				default: ['trace.created', 'experiment.verdict'],
				required: true,
				description: 'UniMem Hub webhook events to listen for',
			},
			{
				displayName: 'Options',
				name: 'options',
				type: 'collection',
				placeholder: 'Add Option',
				default: {},
				options: [
					{
						displayName: 'Hydrate Trace Details',
						name: 'hydrateTrace',
						type: 'boolean',
						default: true,
						description:
							'Whether to fetch the full trace object from UniMem Hub when an event carries a trace_id',
					},
					{
						displayName: 'Verify Signature',
						name: 'verifySignature',
						type: 'boolean',
						default: true,
						description:
							'Whether to verify the X-UniMem-Signature HMAC header using the registered webhook secret',
					},
				],
			},
		],
	};

	webhookMethods = {
		default: {
			async checkExists(this: IHookFunctions): Promise<boolean> {
				const webhookUrl = this.getNodeWebhookUrl('default');
				if (!webhookUrl) {
					return false;
				}
				const staticData = this.getWorkflowStaticData('node');
				const response = await uniMemRequest(this, 'GET', '/api/v1/webhooks', {
					qs: { url: webhookUrl },
				});
				const webhooks = Array.isArray(response.webhooks)
					? (response.webhooks as IDataObject[])
					: [];
				const match = webhooks.find((ep) => ep.enabled === true && ep.matches_url === true);
				if (match && typeof match.id === 'string') {
					staticData.webhookId = match.id;
					return true;
				}
				delete staticData.webhookId;
				return false;
			},

			async create(this: IHookFunctions): Promise<boolean> {
				const webhookUrl = this.getNodeWebhookUrl('default');
				const events = this.getNodeParameter('events', []) as string[];
				const staticData = this.getWorkflowStaticData('node');
				const response = await uniMemRequest(this, 'POST', '/api/v1/webhooks', {
					body: {
						url: webhookUrl,
						events,
					},
				});
				if (!response.id) {
					return false;
				}
				staticData.webhookId = response.id;
				if (typeof response.secret === 'string') {
					staticData.webhookSecret = response.secret;
				}
				return true;
			},

			async delete(this: IHookFunctions): Promise<boolean> {
				const staticData = this.getWorkflowStaticData('node');
				const webhookId = staticData.webhookId as string | undefined;
				if (!webhookId) {
					return true;
				}
				try {
					await uniMemRequest(
						this,
						'DELETE',
						`/api/v1/webhooks/${encodeURIComponent(webhookId)}`,
					);
				} catch (error) {
					throw new NodeApiError(this.getNode(), error as JsonObject);
				} finally {
					delete staticData.webhookId;
					delete staticData.webhookSecret;
				}
				return true;
			},
		},
	};

	async webhook(this: IWebhookFunctions): Promise<IWebhookResponseData> {
		const req = this.getRequestObject();
		const options = this.getNodeParameter('options', {}) as IDataObject;
		const verify = options.verifySignature !== false;
		const hydrateTrace = options.hydrateTrace !== false;
		const staticData = this.getWorkflowStaticData('node');
		const secret = typeof staticData.webhookSecret === 'string' ? staticData.webhookSecret : '';

		const rawBody =
			typeof (req as unknown as { rawBody?: Buffer | string }).rawBody === 'string'
				? (req as unknown as { rawBody: string }).rawBody
				: Buffer.isBuffer((req as unknown as { rawBody?: Buffer }).rawBody)
					? (req as unknown as { rawBody: Buffer }).rawBody.toString('utf8')
					: JSON.stringify(req.body ?? {});

		if (verify && secret) {
			const sigHeader = String(
				req.headers['x-unimem-signature'] ?? req.headers['X-UniMem-Signature'] ?? '',
			);
			if (!verifyUniMemSignature(secret, sigHeader, rawBody)) {
				const res = this.getResponseObject();
				res.status(401).json({ error: 'invalid_signature' });
				return { noWebhookResponse: true };
			}
		}

		const body = (this.getBodyData() ?? {}) as IDataObject;
		const output: IDataObject = { ...body };
		const data = body.data as IDataObject | undefined;
		if (hydrateTrace && data && typeof data.trace_id === 'string' && data.trace_id) {
			try {
				output.trace = await uniMemRequest(
					this,
					'GET',
					`/api/v1/traces/${encodeURIComponent(data.trace_id)}`,
				);
			} catch {
				// Deleted or inaccessible traces still deliver the event metadata cleanly.
			}
		}

		return {
			workflowData: [this.helpers.returnJsonArray([output])],
		};
	}
}
