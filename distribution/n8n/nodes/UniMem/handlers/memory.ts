import type { IDataObject, IExecuteFunctions } from 'n8n-workflow';
import { NodeOperationError } from 'n8n-workflow';

import { parseCsv, uniMemRequest } from '../GenericFunctions';
import {
	buildContextList,
	optionalJsonObject,
	requireJsonArray,
	requireJsonObject,
} from './common';

export async function executeMemory(
	this: IExecuteFunctions,
	operation: string,
	i: number,
): Promise<IDataObject> {
	const context = buildContextList(this.getNodeParameter('contextLabels', i, ''));
	const opts = this.getNodeParameter('memoryOptions', i, {}) as IDataObject;

	switch (operation) {
		case 'turn': {
			const body: IDataObject = {
				session_id: this.getNodeParameter('sessionId', i) as string,
				query: this.getNodeParameter('query', i) as string,
				budget: (opts.budget as number) ?? 600,
			};
			if (opts.turnText) body.text = opts.turnText;
			if (opts.event) body.event = opts.event;
			const payload = optionalJsonObject(this, opts.payloadJson, 'Payload', i);
			if (payload) body.payload = payload;
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/turn', { body, itemIndex: i });
		}
		case 'profile': {
			const body: IDataObject = { limit: (opts.limit as number) ?? 10 };
			if (opts.optionalQuery) body.query = opts.optionalQuery;
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/profile', { body, itemIndex: i });
		}
		case 'recordPut': {
			const payload = requireJsonObject(
				this,
				this.getNodeParameter('recordPayloadJson', i),
				'Record Payload',
				i,
			);
			const body: IDataObject = {
				record: {
					id: this.getNodeParameter('recordId', i) as string,
					kind: this.getNodeParameter('recordKind', i) as string,
					version: this.getNodeParameter('recordVersion', i) as number,
					payload,
					scope: {},
					relations: {},
					provenance: { source: 'n8n' },
				},
			};
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/record-put', { body, itemIndex: i });
		}
		case 'recordSearch': {
			const body: IDataObject = {
				query: this.getNodeParameter('query', i) as string,
				limit: (opts.limit as number) ?? 20,
			};
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/record-search', { body, itemIndex: i });
		}
		case 'recordForget': {
			const body: IDataObject = {
				id: this.getNodeParameter('recordId', i) as string,
				reason: this.getNodeParameter('erasureReason', i) as string,
			};
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/record-forget', { body, itemIndex: i });
		}
		case 'recordReapDue': {
			const limit = (opts.limit as number) ?? 16;
			if (limit < 1 || limit > 100) {
				throw new NodeOperationError(this.getNode(), 'Limit for recordReapDue must be between 1 and 100', {
					itemIndex: i,
				});
			}
			return uniMemRequest(this, 'POST', '/v1/memory/record-reap-due', {
				body: { limit },
				itemIndex: i,
			});
		}
		case 'add': {
			const body: IDataObject = {
				text: this.getNodeParameter('text', i) as string,
				memory_type: (opts.memoryType as string) || 'general',
			};
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/add', { body, itemIndex: i });
		}
		case 'reflect': {
			const body: IDataObject = {
				query: this.getNodeParameter('query', i) as string,
				budget: (opts.budget as number) ?? 600,
			};
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/reflect', { body, itemIndex: i });
		}
		case 'search': {
			const body: IDataObject = {
				query: this.getNodeParameter('query', i) as string,
				limit: (opts.limit as number) ?? 10,
			};
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/search', { body, itemIndex: i });
		}
		case 'memoryOutcome': {
			const body: IDataObject = {
				occasion_id: this.getNodeParameter('occasionId', i) as string,
			};
			if (opts.useReward) {
				body.reward = (opts.reward as number) ?? 1;
			} else {
				body.succeeded = this.getNodeParameter('succeeded', i) as boolean;
			}
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/outcome', { body, itemIndex: i });
		}
		case 'batch': {
			const items = requireJsonArray(
				this,
				this.getNodeParameter('batchItemsJson', i),
				'Batch Items',
				i,
			);
			const body: IDataObject = { items };
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/batch', { body, itemIndex: i });
		}
		case 'propose': {
			const sources = parseCsv(this.getNodeParameter('proposeSources', i));
			if (!sources.length) {
				throw new NodeOperationError(this.getNode(), 'At least one evidence source ID is required', {
					itemIndex: i,
				});
			}
			const body: IDataObject = {
				text: this.getNodeParameter('text', i) as string,
				sources,
			};
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/propose', { body, itemIndex: i });
		}
		case 'checkAction': {
			const body: IDataObject = {
				tool: this.getNodeParameter('actionTool', i) as string,
			};
			const tags = parseCsv(this.getNodeParameter('actionTags', i, ''));
			if (tags.length) body.tags = tags;
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/check-action', { body, itemIndex: i });
		}
		case 'teamRead': {
			const identities = parseCsv(this.getNodeParameter('teamIdentityIds', i));
			if (!identities.length) {
				throw new NodeOperationError(this.getNode(), 'At least one team fact ID is required', {
					itemIndex: i,
				});
			}
			const body: IDataObject = {
				identities,
				team_space: (this.getNodeParameter('teamSpace', i, 'default') as string) || 'default',
			};
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/memory/team-read', { body, itemIndex: i });
		}
		default:
			return {};
	}
}
