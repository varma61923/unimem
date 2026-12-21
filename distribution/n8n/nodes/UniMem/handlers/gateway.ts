import type { IDataObject, IExecuteFunctions } from 'n8n-workflow';

import { uniMemRequest } from '../GenericFunctions';
import { requireJsonArray, requireJsonObject } from './common';

export async function executeGateway(
	this: IExecuteFunctions,
	operation: string,
	i: number,
): Promise<IDataObject> {
	const opts = this.getNodeParameter('gatewayOptions', i, {}) as IDataObject;

	switch (operation) {
		case 'conversationAdd': {
			const messages = requireJsonArray(
				this,
				this.getNodeParameter('messagesJson', i),
				'Messages',
				i,
			);
			const sessionId = this.getNodeParameter('gwSessionId', i) as string;
			return uniMemRequest(this, 'POST', '/v1/conversation/add', {
				body: {
					space: (opts.space as string) || sessionId,
					session: sessionId,
					messages,
				},
				itemIndex: i,
			});
		}
		case 'conversationDelete': {
			const sessionId = this.getNodeParameter('gwSessionId', i) as string;
			return uniMemRequest(this, 'POST', '/v1/conversation/delete', {
				body: {
					space: (opts.space as string) || sessionId,
					session: sessionId,
				},
				itemIndex: i,
			});
		}
		case 'conversationRecall':
			return uniMemRequest(this, 'POST', '/v1/conversation/recall', {
				body: {
					space: (opts.space as string) || 'default',
					question: this.getNodeParameter('gwQuery', i) as string,
					budget: (opts.budget as number) ?? 600,
				},
				itemIndex: i,
			});
		case 'conversationSummarize': {
			const sessionId = this.getNodeParameter('gwSessionId', i) as string;
			return uniMemRequest(this, 'POST', '/v1/conversation/summarize', {
				body: {
					space: (opts.space as string) || sessionId,
					session: sessionId,
				},
				itemIndex: i,
			});
		}
		case 'conversationSessions': {
			const qs: IDataObject = {
				space: (opts.space as string) || 'default',
				limit: (opts.limit as number) ?? 20,
			};
			return uniMemRequest(this, 'GET', '/v1/conversation/sessions', { qs, itemIndex: i });
		}
		case 'workingMemory': {
			const sessionId = this.getNodeParameter('gwSessionId', i) as string;
			return uniMemRequest(this, 'POST', '/v1/working-memory', {
				body: {
					space: (opts.space as string) || sessionId,
					session: sessionId,
					question: this.getNodeParameter('gwQuery', i) as string,
					budget: (opts.budget as number) ?? 600,
				},
				itemIndex: i,
			});
		}
		case 'recall': {
			const occasionId =
				typeof opts.occasionId === 'string' && opts.occasionId.trim()
					? opts.occasionId.trim()
					: `n8n-${Date.now()}-${i}`;
			return uniMemRequest(this, 'POST', '/v1/recall', {
				body: {
					occasion_id: occasionId,
					query: this.getNodeParameter('gwQuery', i) as string,
					top_k: (opts.topK as number) ?? 5,
				},
				itemIndex: i,
			});
		}
		case 'episode': {
			const episode = requireJsonObject(
				this,
				this.getNodeParameter('episodeJson', i),
				'Episode',
				i,
			);
			return uniMemRequest(this, 'POST', '/v1/episode', {
				body: episode,
				itemIndex: i,
			});
		}
		case 'palace':
			return uniMemRequest(this, 'GET', '/v1/palace', { itemIndex: i });
		case 'ledgerExecutive':
			return uniMemRequest(this, 'GET', '/v1/ledger/executive', { itemIndex: i });
		case 'ledgerDigest':
			return uniMemRequest(this, 'GET', '/v1/ledger/digest', {
				qs: { days: (opts.days as number) ?? 7 },
				itemIndex: i,
			});
		case 'gatewayStatus':
			return uniMemRequest(this, 'GET', '/v1/status', { itemIndex: i });
		default:
			return {};
	}
}
