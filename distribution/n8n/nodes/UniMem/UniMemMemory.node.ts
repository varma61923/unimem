import { createHash, randomUUID } from 'node:crypto';
import {
	BaseChatHistory,
	type Message,
	supplyMemory,
	WindowedChatMemory,
} from '@n8n/ai-node-sdk';
import type {
	IDataObject,
	INodeType,
	INodeTypeDescription,
	ISupplyDataFunctions,
	JsonObject,
	SupplyData,
} from 'n8n-workflow';
import { NodeApiError, NodeConnectionTypes, NodeOperationError } from 'n8n-workflow';

import { parseCsv, uniMemRequest } from './GenericFunctions';

interface StoredEpisodeRecord {
	id?: string;
	kind?: string;
	payload?: {
		text?: string;
		role?: string;
		session_id?: string;
		seq?: number;
	};
}

class UniMemChatHistory extends BaseChatHistory {
	private sequence = 0;

	constructor(
		private readonly context: ISupplyDataFunctions,
		private readonly sessionId: string,
		private readonly extraContext: string[],
		private readonly recallBudget: number,
		private readonly windowSize: number,
		private readonly includeGovernedMemory: boolean,
		private readonly captureTurns: boolean,
		private readonly deploymentMode: 'hub' | 'gateway',
	) {
		super();
	}

	private sessionContext(): string[] {
		return [...new Set([`session:${this.sessionId}`, ...this.extraContext])];
	}

	async getMessages(): Promise<Message[]> {
		const messages: Message[] = [];
		const context = this.sessionContext();

		if (this.includeGovernedMemory) {
			const profile = await uniMemRequest(this.context, 'POST', '/v1/memory/profile', {
				body: {
					query: this.sessionId,
					limit: 10,
					context: this.extraContext,
				},
			});
			const staticItems = Array.isArray(profile.static) ? (profile.static as IDataObject[]) : [];
			const dynamicItems = Array.isArray(profile.dynamic) ? (profile.dynamic as IDataObject[]) : [];
			const lines = [...staticItems, ...dynamicItems]
				.map((item) => (typeof item.text === 'string' ? item.text.trim() : ''))
				.filter(Boolean);
			if (lines.length > 0) {
				messages.push({
					role: 'system',
					content: [
						{
							type: 'text',
							text: `UniMem governed profile:\n${lines.map((line) => `- ${line}`).join('\n')}`,
						},
					],
				});
			}
		}

		if (this.deploymentMode === 'gateway') {
			const stored = await uniMemRequest(this.context, 'POST', '/v1/conversation/messages', {
				body: {
					space: this.sessionId,
					session: this.sessionId,
					limit: Math.max(1, Math.min(500, this.windowSize * 2)),
					tail: true,
				},
			});
			const storedMessages = Array.isArray(stored.messages) ? (stored.messages as IDataObject[]) : [];
			for (const storedMessage of storedMessages) {
				const role =
					storedMessage.role === 'assistant' || storedMessage.role === 'system' || storedMessage.role === 'user'
						? storedMessage.role
						: 'user';
				const text = typeof storedMessage.text === 'string' ? storedMessage.text : '';
				if (text) {
					messages.push({
						role,
						content: [{ type: 'text', text }],
					});
				}
			}
			return messages;
		}

		const desiredCount = Math.max(1, Math.min(1000, this.windowSize * 2));
		const fetchLimit = Math.min(1000, Math.max(desiredCount * 4, 100));
		const found = await uniMemRequest(this.context, 'POST', '/v1/memory/record-search', {
			body: {
				query: '',
				limit: fetchLimit,
				tail: true,
				context,
			},
		});
		const records = Array.isArray(found.results) ? (found.results as StoredEpisodeRecord[]) : [];
		const episodes = records
			.filter(
				(rec) =>
					rec.kind === 'episode' &&
					typeof rec.id === 'string' &&
					rec.id.startsWith('msg-') &&
					rec.payload?.session_id === this.sessionId,
			)
			.sort((a, b) => (a.payload?.seq ?? 0) - (b.payload?.seq ?? 0))
			.slice(-desiredCount);

		for (const ep of episodes) {
			const text = ep.payload?.text ?? '';
			if (!text) continue;
			const rawRole = ep.payload?.role;
			const role =
				rawRole === 'assistant' || rawRole === 'system' || rawRole === 'user' ? rawRole : 'user';
			messages.push({
				role,
				content: [{ type: 'text', text }],
			});
		}

		return messages;
	}

	async addMessage(message: Message): Promise<void> {
		const text = message.content
			.filter((part) => part.type === 'text')
			.map((part) => (part as { text?: string }).text ?? '')
			.join('\n')
			.trim();
		if (!text) {
			return;
		}

		if (this.deploymentMode === 'gateway') {
			await uniMemRequest(this.context, 'POST', '/v1/conversation/add', {
				body: {
					space: this.sessionId,
					session: this.sessionId,
					messages: [{ role: message.role, content: text }],
				},
			});
		} else {
			this.sequence += 1;
			const seq = Date.now() * 1000 + (this.sequence % 1000);
			const sessionHash = createHash('sha256').update(this.sessionId).digest('hex').slice(0, 12);
			const recordId = `msg-${sessionHash}-${seq}-${randomUUID().slice(0, 8)}`;
			await uniMemRequest(this.context, 'POST', '/v1/memory/record-put', {
				body: {
					record: {
						id: recordId,
						kind: 'episode',
						version: 1,
						payload: {
							text,
							role: message.role,
							session_id: this.sessionId,
							seq,
						},
						scope: {},
						relations: {},
						provenance: { source: 'n8n-ai-memory' },
					},
					context: this.sessionContext(),
				},
			});
		}

		if (this.captureTurns && message.role === 'user') {
			await uniMemRequest(this.context, 'POST', '/v1/memory/turn', {
				body: {
					session_id: this.sessionId,
					query: text.slice(0, 4000),
					text: text.slice(0, 4000),
					budget: this.recallBudget,
					context: this.extraContext,
				},
			});
		}
	}

	async clear(): Promise<void> {
		if (this.deploymentMode === 'gateway') {
			await uniMemRequest(this.context, 'POST', '/v1/conversation/delete', {
				body: {
					space: this.sessionId,
					session: this.sessionId,
				},
			});
			return;
		}

		const context = this.sessionContext();
		for (let batch = 0; batch < 100; batch++) {
			const found = await uniMemRequest(this.context, 'POST', '/v1/memory/record-search', {
				body: {
					query: '',
					limit: 1000,
					tail: true,
					context,
				},
			});
			const records = Array.isArray(found.results) ? (found.results as StoredEpisodeRecord[]) : [];
			const targets = records.filter(
				(rec) =>
					rec.id &&
					rec.id.startsWith('msg-') &&
					rec.kind === 'episode' &&
					rec.payload?.session_id === this.sessionId,
			);
			if (targets.length === 0) {
				return;
			}
			const deleteConcurrency = 8;
			for (let idx = 0; idx < targets.length; idx += deleteConcurrency) {
				const slice = targets.slice(idx, idx + deleteConcurrency);
				await Promise.all(
					slice.map((rec) =>
						uniMemRequest(this.context, 'POST', '/v1/memory/record-forget', {
							body: {
								id: rec.id,
								reason: 'n8n_memory_clear',
								context,
							},
						}),
					),
				);
			}
		}
		throw new NodeOperationError(
			this.context.getNode(),
			'UniMem memory clear did not converge after 100,000 records',
		);
	}
}

class UniMemWindowedChatMemory extends WindowedChatMemory {
	constructor(
		private readonly history: UniMemChatHistory,
		private readonly maxTurns: number,
	) {
		super(history, { windowSize: maxTurns });
	}

	async loadMessages(): Promise<Message[]> {
		const allMessages = await this.history.getMessages();
		if (allMessages.length === 0) {
			return [];
		}
		const maxMessages = this.maxTurns * 2;
		const hasLeadingProfile =
			allMessages[0].role === 'system' &&
			allMessages[0].content.some(
				(part) =>
					part.type === 'text' &&
					typeof (part as { text?: string }).text === 'string' &&
					(part as { text: string }).text.startsWith('UniMem governed profile:\n'),
			);
		if (!hasLeadingProfile) {
			return allMessages.slice(-maxMessages);
		}
		return [allMessages[0], ...allMessages.slice(1).slice(-maxMessages)];
	}
}

export class UniMemMemory implements INodeType {
	description: INodeTypeDescription = {
		displayName: 'UniMem Memory',
		name: 'uniMemMemory',
		icon: { light: 'file:unimem.svg', dark: 'file:unimem.dark.svg' },
		group: ['transform'],
		version: [1],
		subtitle: '={{$parameter["sessionId"]}}',
		description: 'Persistent, governed conversational and profile memory backed by UniMem',
		defaults: {
			name: 'UniMem Memory',
		},
		inputs: [],
		outputs: [NodeConnectionTypes.AiMemory],
		credentials: [
			{
				name: 'uniMemApi',
				required: true,
			},
		],
		properties: [
			{
				displayName: 'Session ID',
				name: 'sessionId',
				type: 'string',
				required: true,
				default: '={{ $json.sessionId || "default" }}',
				description: 'Unique identifier for this conversation or agent session',
			},
			{
				displayName: 'Context Window Length',
				name: 'contextWindowLength',
				type: 'number',
				typeOptions: { minValue: 1, maxValue: 100 },
				default: 10,
				description: 'Number of recent user/assistant turn pairs to supply to the AI Agent',
			},
			{
				displayName: 'Context Scope Labels',
				name: 'contextLabels',
				type: 'string',
				default: '',
				placeholder: 'user:alice,agent:support',
				description: 'Comma-separated UniMem scope labels for tenant/agent/user isolation',
			},
			{
				displayName: 'Include Governed Profile',
				name: 'includeGovernedMemory',
				type: 'boolean',
				default: true,
				description: 'Whether to include UniMem governed dynamic/static profile memories',
			},
			{
				displayName: 'Capture Turns for Profile Learning',
				name: 'captureTurns',
				type: 'boolean',
				default: true,
				description: 'Whether to forward user messages to /v1/memory/turn for profile updates',
			},
			{
				displayName: 'Recall Token Budget',
				name: 'recallBudget',
				type: 'number',
				typeOptions: { minValue: 50, maxValue: 4000 },
				default: 600,
				description: 'Token budget for UniMem governed memory recall',
			},
			{
				displayName: 'Backend Mode',
				name: 'backendMode',
				type: 'options',
				options: [
					{ name: 'UniMem Hub (Records + Turn)', value: 'hub' },
					{ name: 'UniMem Local Gateway (Conversation + Turn)', value: 'gateway' },
				],
				default: 'hub',
				description: 'Whether the configured Base URL is a UniMem Hub or Local Gateway',
			},
		],
	};

	async supplyData(this: ISupplyDataFunctions, itemIndex: number): Promise<SupplyData> {
		try {
			const sessionId = (this.getNodeParameter('sessionId', itemIndex) as string).trim() || 'default';
			const configuredWindowSize = this.getNodeParameter('contextWindowLength', itemIndex, 10) as number;
			const windowSize = Math.max(1, Math.min(100, Math.floor(Number(configuredWindowSize) || 10)));
			const extraContext = parseCsv(this.getNodeParameter('contextLabels', itemIndex, ''));
			const includeGovernedMemory = this.getNodeParameter(
				'includeGovernedMemory',
				itemIndex,
				true,
			) as boolean;
			const captureTurns = this.getNodeParameter('captureTurns', itemIndex, true) as boolean;
			const recallBudget = this.getNodeParameter('recallBudget', itemIndex, 600) as number;
			const deploymentMode = this.getNodeParameter('backendMode', itemIndex, 'hub') as
				| 'hub'
				| 'gateway';
			const credentials = (await this.getCredentials('uniMemApi')) as {
				deploymentMode?: 'hub' | 'gateway';
			};
			const credMode = credentials.deploymentMode ?? 'hub';
			if (credMode !== deploymentMode) {
				throw new NodeOperationError(
					this.getNode(),
					`UniMem Memory Backend Mode is "${deploymentMode}", but credentials are configured for "${credMode}"`,
					{ itemIndex },
				);
			}

			const history = new UniMemChatHistory(
				this,
				sessionId,
				extraContext,
				recallBudget,
				windowSize,
				includeGovernedMemory,
				captureTurns,
				deploymentMode,
			);
			const memory = new UniMemWindowedChatMemory(history, windowSize);
			return supplyMemory(this, memory);
		} catch (error) {
			if (error instanceof NodeOperationError) {
				throw new NodeOperationError(this.getNode(), error as Error, { itemIndex });
			}
			throw new NodeApiError(this.getNode(), error as JsonObject, { itemIndex });
		}
	}
}
