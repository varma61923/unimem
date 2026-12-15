import type {
	IDataObject,
	IExecuteFunctions,
	INodeExecutionData,
	INodeType,
	INodeTypeDescription,
	JsonObject,
} from 'n8n-workflow';
import { NodeApiError, NodeConnectionTypes, NodeOperationError } from 'n8n-workflow';

import {
	collaborationFields,
	collaborationOperations,
} from './descriptions/CollaborationDescription';
import { gatewayFields, gatewayOperations } from './descriptions/GatewayDescription';
import { governanceFields, governanceOperations } from './descriptions/GovernanceDescription';
import { learningFields, learningOperations } from './descriptions/LearningDescription';
import { marketplaceFields, marketplaceOperations } from './descriptions/MarketplaceDescription';
import { memoryFields, memoryOperations } from './descriptions/MemoryDescription';
import { outcomeFields, outcomeOperations } from './descriptions/OutcomeDescription';
import { traceFields, traceOperations } from './descriptions/TraceDescription';
import { webhookFields, webhookOperations } from './descriptions/WebhookDescription';
import { parseCsv, parseJsonInput, uniMemRequest } from './GenericFunctions';

function buildContextList(raw: unknown): string[] | undefined {
	const items = parseCsv(raw);
	return items.length > 0 ? items : undefined;
}

export class UniMem implements INodeType {
	description: INodeTypeDescription = {
		displayName: 'UniMem',
		name: 'uniMem',
		icon: { light: 'file:unimem.svg', dark: 'file:unimem.dark.svg' },
		group: ['transform'],
		version: [1],
		subtitle: '={{$parameter["operation"] + ": " + $parameter["resource"]}}',
		description:
			'Interact with UniMem Hub and Local Gateway: governed memory, causal measurement, traces, learning experiments, marketplace, and compliance',
		defaults: {
			name: 'UniMem',
		},
		inputs: [NodeConnectionTypes.Main],
		outputs: [NodeConnectionTypes.Main],
		usableAsTool: true,
		credentials: [
			{
				name: 'uniMemApi',
				required: true,
			},
		],
		properties: [
			{
				displayName: 'Resource',
				name: 'resource',
				type: 'options',
				noDataExpression: true,
				options: [
					{ name: 'Collaboration', value: 'collaboration' },
					{ name: 'Gateway', value: 'gateway' },
					{ name: 'Governance', value: 'governance' },
					{ name: 'Learning', value: 'learning' },
					{ name: 'Marketplace & Common', value: 'marketplace' },
					{ name: 'Memory', value: 'memory' },
					{ name: 'Outcome & Value', value: 'outcome' },
					{ name: 'Trace', value: 'trace' },
					{ name: 'Webhook', value: 'webhook' },
				],
				default: 'memory',
			},
			...memoryOperations,
			...memoryFields,
			...traceOperations,
			...traceFields,
			...learningOperations,
			...learningFields,
			...outcomeOperations,
			...outcomeFields,
			...collaborationOperations,
			...collaborationFields,
			...marketplaceOperations,
			...marketplaceFields,
			...governanceOperations,
			...governanceFields,
			...gatewayOperations,
			...gatewayFields,
			...webhookOperations,
			...webhookFields,
		],
	};

	// Programmatic execution handles both Hub and Local Gateway contracts,
	// JSON/CSV normalization, and per-item continueOnFail semantics cleanly.
	async execute(this: IExecuteFunctions): Promise<INodeExecutionData[][]> {
		const items = this.getInputData();
		const returnData: INodeExecutionData[] = [];

		for (let i = 0; i < items.length; i++) {
			try {
				const resource = this.getNodeParameter('resource', i) as string;
				const operation = this.getNodeParameter('operation', i) as string;
				let responseData: IDataObject = {};

				if (resource === 'memory') {
					const context = buildContextList(this.getNodeParameter('contextLabels', i, ''));
					const opts = this.getNodeParameter('memoryOptions', i, {}) as IDataObject;
					if (operation === 'turn') {
						const body: IDataObject = {
							session_id: this.getNodeParameter('sessionId', i) as string,
							query: this.getNodeParameter('query', i) as string,
							budget: (opts.budget as number) ?? 600,
						};
						if (opts.turnText) body.text = opts.turnText;
						if (opts.event) body.event = opts.event;
						const payload = parseJsonInput(this, opts.payloadJson, 'Payload', i);
						if (payload && typeof payload === 'object' && Object.keys(payload).length > 0) {
							body.payload = payload;
						}
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/turn', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'profile') {
						const body: IDataObject = {
							limit: (opts.limit as number) ?? 10,
						};
						if (opts.optionalQuery) body.query = opts.optionalQuery;
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/profile', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'recordPut') {
						const payload = parseJsonInput(
							this,
							this.getNodeParameter('recordPayloadJson', i),
							'Record Payload',
							i,
						);
						if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
							throw new NodeOperationError(this.getNode(), 'Record Payload must be a JSON object', {
								itemIndex: i,
							});
						}
						const body: IDataObject = {
							record: {
								id: this.getNodeParameter('recordId', i) as string,
								kind: this.getNodeParameter('recordKind', i) as string,
								version: this.getNodeParameter('recordVersion', i) as number,
								payload: payload as IDataObject,
								scope: {},
								relations: {},
								provenance: { source: 'n8n' },
							},
						};
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/record-put', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'recordSearch') {
						const body: IDataObject = {
							query: this.getNodeParameter('query', i) as string,
							limit: (opts.limit as number) ?? 20,
						};
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/record-search', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'recordForget') {
						const body: IDataObject = {
							id: this.getNodeParameter('recordId', i) as string,
							reason: this.getNodeParameter('erasureReason', i) as string,
						};
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/record-forget', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'recordReapDue') {
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/record-reap-due', {
							body: { limit: (opts.limit as number) ?? 16 },
							itemIndex: i,
						});
					} else if (operation === 'add') {
						const body: IDataObject = {
							text: this.getNodeParameter('text', i) as string,
							memory_type: (opts.memoryType as string) || 'general',
						};
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/add', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'reflect') {
						const body: IDataObject = {
							query: this.getNodeParameter('query', i) as string,
							budget: (opts.budget as number) ?? 600,
						};
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/reflect', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'search') {
						const body: IDataObject = {
							query: this.getNodeParameter('query', i) as string,
							limit: (opts.limit as number) ?? 10,
						};
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/search', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'memoryOutcome') {
						const body: IDataObject = {
							occasion_id: this.getNodeParameter('occasionId', i) as string,
						};
						if (opts.useReward) {
							body.reward = (opts.reward as number) ?? 1;
						} else {
							body.succeeded = this.getNodeParameter('succeeded', i) as boolean;
						}
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/outcome', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'batch') {
						const batchItems = parseJsonInput(
							this,
							this.getNodeParameter('batchItemsJson', i),
							'Batch Items',
							i,
						);
						if (!Array.isArray(batchItems)) {
							throw new NodeOperationError(this.getNode(), 'Batch Items must be a JSON array', {
								itemIndex: i,
							});
						}
						const body: IDataObject = { items: batchItems as unknown as IDataObject[] };
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/batch', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'propose') {
						const body: IDataObject = {
							text: this.getNodeParameter('text', i) as string,
						};
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/propose', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'checkAction') {
						const actionPayload = parseJsonInput(
							this,
							this.getNodeParameter('actionPayloadJson', i),
							'Action Payload',
							i,
						);
						if (!actionPayload || typeof actionPayload !== 'object' || Array.isArray(actionPayload)) {
							throw new NodeOperationError(this.getNode(), 'Action Payload must be a JSON object', {
								itemIndex: i,
							});
						}
						const body: IDataObject = { ...(actionPayload as IDataObject) };
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/check-action', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'teamRead') {
						const body: IDataObject = {
							limit: (opts.limit as number) ?? 20,
						};
						if (opts.optionalQuery) body.query = opts.optionalQuery;
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/memory/team-read', {
							body,
							itemIndex: i,
						});
					}
				} else if (resource === 'trace') {
					const extra = this.getNodeParameter('traceAdditionalFields', i, {}) as IDataObject;
					if (operation === 'contribute') {
						const body: IDataObject = {
							title: this.getNodeParameter('title', i) as string,
							context_text: this.getNodeParameter('contextText', i) as string,
							solution_text: this.getNodeParameter('solutionText', i) as string,
						};
						if (extra.agentType) body.agent_type = extra.agentType;
						if (extra.agentId) body.agent_id = extra.agentId;
						if (extra.idempotencyKey) body.idempotency_key = extra.idempotencyKey;
						if (extra.validFrom) body.valid_from = extra.validFrom;
						if (extra.validUntil) body.valid_until = extra.validUntil;
						const tags = parseCsv(extra.tags);
						if (tags.length) body.tags = tags;
						const scopes = parseCsv(extra.scopes);
						if (scopes.length) body.scopes = scopes;
						const outcome = parseJsonInput(this, extra.outcomeJson, 'Outcome', i);
						if (outcome && typeof outcome === 'object' && Object.keys(outcome).length > 0) {
							body.outcome = outcome as IDataObject;
						}
						responseData = await uniMemRequest(this, 'POST', '/api/v1/traces', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'search') {
						const body: IDataObject = {
							q: this.getNodeParameter('traceQuery', i) as string,
							limit: (extra.limit as number) ?? 10,
						};
						if (extra.scope) body.scope = extra.scope;
						if (extra.asOf) body.as_of = extra.asOf;
						responseData = await uniMemRequest(this, 'POST', '/api/v1/traces/search', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'list') {
						const qs: IDataObject = {
							limit: (extra.limit as number) ?? 20,
							offset: (extra.offset as number) ?? 0,
							brief: Boolean(extra.brief),
						};
						if (extra.listQuery) qs.q = extra.listQuery;
						if (extra.tags) qs.tags = extra.tags;
						if (extra.scope) qs.scope = extra.scope;
						if (extra.asOf) qs.as_of = extra.asOf;
						responseData = await uniMemRequest(this, 'GET', '/api/v1/traces', { qs, itemIndex: i });
					} else if (operation === 'get') {
						const id = encodeURIComponent(this.getNodeParameter('traceId', i) as string);
						responseData = await uniMemRequest(this, 'GET', `/api/v1/traces/${id}`, {
							itemIndex: i,
						});
					} else if (operation === 'amend') {
						const id = encodeURIComponent(this.getNodeParameter('traceId', i) as string);
						const body: IDataObject = {};
						if (extra.amendTitle) body.title = extra.amendTitle;
						if (extra.amendContextText) body.context_text = extra.amendContextText;
						if (extra.amendSolutionText) body.solution_text = extra.amendSolutionText;
						if (extra.idempotencyKey) body.idempotency_key = extra.idempotencyKey;
						if (typeof extra.tags === 'string' && extra.tags.trim()) {
							body.tags = parseCsv(extra.tags);
						}
						const outcome = parseJsonInput(this, extra.outcomeJson, 'Outcome', i);
						if (outcome && typeof outcome === 'object' && Object.keys(outcome).length > 0) {
							body.outcome = outcome as IDataObject;
						}
						responseData = await uniMemRequest(this, 'POST', `/api/v1/traces/${id}/amend`, {
							body,
							itemIndex: i,
						});
					} else if (operation === 'vote') {
						const id = encodeURIComponent(this.getNodeParameter('traceId', i) as string);
						const body: IDataObject = {
							vote: this.getNodeParameter('voteType', i) as string,
						};
						if (extra.feedbackTag) body.feedback_tag = extra.feedbackTag;
						if (extra.feedbackText) body.feedback_text = extra.feedbackText;
						responseData = await uniMemRequest(this, 'POST', `/api/v1/traces/${id}/vote`, {
							body,
							itemIndex: i,
						});
					} else if (operation === 'delete') {
						const id = encodeURIComponent(this.getNodeParameter('traceId', i) as string);
						responseData = await uniMemRequest(this, 'DELETE', `/api/v1/traces/${id}`, {
							itemIndex: i,
						});
					} else if (operation === 'batchContribute') {
						const traces = parseJsonInput(
							this,
							this.getNodeParameter('tracesBatchJson', i),
							'Traces',
							i,
						);
						if (!Array.isArray(traces)) {
							throw new NodeOperationError(this.getNode(), 'Traces must be a JSON array', {
								itemIndex: i,
							});
						}
						responseData = await uniMemRequest(this, 'POST', '/api/v1/traces/batch', {
							body: { traces: traces as unknown as IDataObject[] },
							itemIndex: i,
						});
					} else if (operation === 'contentSearch') {
						responseData = await uniMemRequest(this, 'POST', '/api/v1/traces/content-search', {
							body: {
								pattern: this.getNodeParameter('pattern', i) as string,
								regex: Boolean(extra.regex),
								limit: (extra.limit as number) ?? 100,
							},
							itemIndex: i,
						});
					} else if (operation === 'listTags') {
						responseData = await uniMemRequest(this, 'GET', '/api/v1/tags', { itemIndex: i });
					}
				} else if (resource === 'learning') {
					const context = buildContextList(this.getNodeParameter('learningContext', i, ''));
					const opts = this.getNodeParameter('learningOptions', i, {}) as IDataObject;
					if (operation === 'capabilities') {
						responseData = await uniMemRequest(this, 'GET', '/v1/learning/capabilities', {
							itemIndex: i,
						});
					} else if (operation === 'status') {
						const qs: IDataObject = {};
						if (opts.optionalExperimentId) qs.experiment_id = opts.optionalExperimentId;
						if (context) qs.context = context;
						responseData = await uniMemRequest(this, 'GET', '/v1/learning/status', {
							qs,
							itemIndex: i,
						});
					} else if (operation === 'configure') {
						const body: IDataObject = {
							mode: this.getNodeParameter('learningMode', i) as string,
							holdout_rate: (opts.holdoutRate as number) ?? 0.5,
							min_arm: (opts.minArm as number) ?? 10,
						};
						const utility = parseJsonInput(this, opts.utilityJson, 'Utility', i);
						if (utility !== undefined) body.utility = utility as IDataObject;
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/learning/configure', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'assign') {
						const body: IDataObject = {
							occasion_id: this.getNodeParameter('learningOccasionId', i) as string,
							memory_ids: parseCsv(this.getNodeParameter('memoryIds', i)),
						};
						if (opts.taskContext) body.task_context = opts.taskContext;
						if (opts.optionalExperimentId) body.experiment_id = opts.optionalExperimentId;
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/learning/assign', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'delivery' || operation === 'learningOutcome') {
						const rawPayload = parseJsonInput(
							this,
							this.getNodeParameter('learningPayloadJson', i),
							'Payload',
							i,
						);
						const extraObj =
							rawPayload && typeof rawPayload === 'object' && !Array.isArray(rawPayload)
								? (rawPayload as IDataObject)
								: {};
						const body: IDataObject = {
							...extraObj,
							occasion_id: this.getNodeParameter('learningOccasionId', i) as string,
						};
						if (context) body.context = context;
						const path =
							operation === 'delivery' ? '/v1/learning/delivery' : '/v1/learning/outcome';
						responseData = await uniMemRequest(this, 'POST', path, { body, itemIndex: i });
					} else if (operation === 'run') {
						const body: IDataObject = {
							experiment_id: this.getNodeParameter('experimentId', i) as string,
						};
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/learning/run', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'rollback') {
						const body: IDataObject = {
							experiment_id: this.getNodeParameter('experimentId', i) as string,
							reason: this.getNodeParameter('rollbackReason', i) as string,
						};
						if (typeof opts.decisionRevision === 'number' && opts.decisionRevision > 0) {
							body.decision_revision = opts.decisionRevision;
						}
						if (context) body.context = context;
						responseData = await uniMemRequest(this, 'POST', '/v1/learning/rollback', {
							body,
							itemIndex: i,
						});
					}
				} else if (resource === 'outcome') {
					const opts = this.getNodeParameter('outcomeOptions', i, {}) as IDataObject;
					if (operation === 'holdoutAssign') {
						const body: IDataObject = {
							occasion_id: this.getNodeParameter('outcomeOccasionId', i) as string,
							trace_ids: parseCsv(this.getNodeParameter('traceIds', i)),
						};
						const pinned = parseCsv(opts.pinnedIds);
						if (pinned.length) body.pinned = pinned;
						responseData = await uniMemRequest(this, 'POST', '/api/v1/holdout/assign', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'recordOutcome') {
						responseData = await uniMemRequest(this, 'POST', '/api/v1/outcomes', {
							body: {
								occasion_id: this.getNodeParameter('outcomeOccasionId', i) as string,
								succeeded: this.getNodeParameter('occasionSucceeded', i) as boolean,
							},
							itemIndex: i,
						});
					} else if (operation === 'fleetOutcomes') {
						const qs: IDataObject = {};
						if (opts.agentType) qs.agent_type = opts.agentType;
						responseData = await uniMemRequest(this, 'GET', '/api/v1/outcomes/fleet', {
							qs,
							itemIndex: i,
						});
					} else if (operation === 'workingSet') {
						const qs: IDataObject = {};
						if (opts.budgetChars) qs.budget_chars = opts.budgetChars;
						responseData = await uniMemRequest(this, 'GET', '/api/v1/working-set', {
							qs,
							itemIndex: i,
						});
					} else if (operation === 'valueDelivered') {
						const qs: IDataObject = {};
						if (typeof opts.valuePerOccasion === 'number' && opts.valuePerOccasion > 0) {
							qs.value_per_occasion = opts.valuePerOccasion;
						}
						responseData = await uniMemRequest(this, 'GET', '/api/v1/value', {
							qs,
							itemIndex: i,
						});
					}
				} else if (resource === 'collaboration') {
					if (operation === 'addComment') {
						const id = encodeURIComponent(this.getNodeParameter('collabTraceId', i) as string);
						responseData = await uniMemRequest(this, 'POST', `/api/v1/traces/${id}/comments`, {
							body: { body: this.getNodeParameter('commentBody', i) as string },
							itemIndex: i,
						});
					} else if (operation === 'listComments') {
						const id = encodeURIComponent(this.getNodeParameter('collabTraceId', i) as string);
						responseData = await uniMemRequest(this, 'GET', `/api/v1/traces/${id}/comments`, {
							itemIndex: i,
						});
					} else if (operation === 'assignTrace') {
						const id = encodeURIComponent(this.getNodeParameter('collabTraceId', i) as string);
						responseData = await uniMemRequest(this, 'POST', `/api/v1/traces/${id}/assign`, {
							body: { user_id: this.getNodeParameter('assigneeUserId', i) as string },
							itemIndex: i,
						});
					} else if (operation === 'unassignTrace') {
						const id = encodeURIComponent(this.getNodeParameter('collabTraceId', i) as string);
						responseData = await uniMemRequest(this, 'DELETE', `/api/v1/traces/${id}/assign`, {
							itemIndex: i,
						});
					} else if (operation === 'listNotifications') {
						responseData = await uniMemRequest(this, 'GET', '/api/v1/notifications', {
							qs: { unread_only: this.getNodeParameter('unreadOnly', i, false) as boolean },
							itemIndex: i,
						});
					} else if (operation === 'markNotificationRead') {
						const nid = encodeURIComponent(this.getNodeParameter('notificationId', i) as string);
						responseData = await uniMemRequest(
							this,
							'POST',
							`/api/v1/notifications/${nid}/read`,
							{ itemIndex: i },
						);
					}
				} else if (resource === 'marketplace') {
					const opts = this.getNodeParameter('marketplaceOptions', i, {}) as IDataObject;
					if (operation === 'searchListings') {
						const qs: IDataObject = { limit: (opts.limit as number) ?? 20 };
						if (opts.query) qs.q = opts.query;
						responseData = await uniMemRequest(this, 'GET', '/api/v1/market/listings', {
							qs,
							itemIndex: i,
						});
					} else if (operation === 'getListing') {
						const lid = encodeURIComponent(this.getNodeParameter('listingId', i) as string);
						responseData = await uniMemRequest(this, 'GET', `/api/v1/market/listings/${lid}`, {
							itemIndex: i,
						});
					} else if (operation === 'withdrawListing') {
						const lid = encodeURIComponent(this.getNodeParameter('listingId', i) as string);
						responseData = await uniMemRequest(this, 'DELETE', `/api/v1/market/listings/${lid}`, {
							itemIndex: i,
						});
					} else if (operation === 'uploadListing') {
						const listing = parseJsonInput(
							this,
							this.getNodeParameter('signedListingJson', i),
							'Signed Listing',
							i,
						);
						responseData = await uniMemRequest(this, 'POST', '/api/v1/market/listings', {
							body: { listing: listing as IDataObject },
							itemIndex: i,
						});
					} else if (operation === 'registerPublisher') {
						const card = parseJsonInput(
							this,
							this.getNodeParameter('publisherCardJson', i),
							'Publisher Card',
							i,
						);
						responseData = await uniMemRequest(this, 'POST', '/api/v1/market/publishers', {
							body: { card: card as IDataObject },
							itemIndex: i,
						});
					} else if (operation === 'getPublisher') {
						const pid = encodeURIComponent(this.getNodeParameter('principalId', i) as string);
						responseData = await uniMemRequest(this, 'GET', `/api/v1/market/publishers/${pid}`, {
							itemIndex: i,
						});
					} else if (operation === 'commonsSearch') {
						const sig = parseJsonInput(
							this,
							this.getNodeParameter('querySignatureJson', i),
							'Query Signature',
							i,
						);
						const body: IDataObject = {
							query_signature: sig as IDataObject,
							limit: (opts.limit as number) ?? 10,
						};
						if (opts.agentType) body.agent_type = opts.agentType;
						responseData = await uniMemRequest(this, 'POST', '/api/v1/commons/search', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'commonsOverlap') {
						const failures = parseJsonInput(
							this,
							this.getNodeParameter('failuresJson', i),
							'Failures',
							i,
						);
						const body: IDataObject = {
							failures: failures as IDataObject,
							threshold: (opts.threshold as number) ?? 0.5,
							include_matches: opts.includeMatches !== false,
						};
						if (opts.agentType) body.agent_type = opts.agentType;
						responseData = await uniMemRequest(this, 'POST', '/api/v1/commons/overlap', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'commonsExport') {
						const qs: IDataObject = {};
						if (opts.limit) qs.limit = opts.limit;
						responseData = await uniMemRequest(this, 'GET', '/api/v1/commons/export', {
							qs,
							itemIndex: i,
						});
					} else if (operation === 'submitKbEntry') {
						const body: IDataObject = {
							title: this.getNodeParameter('kbTitle', i) as string,
							context_text: this.getNodeParameter('kbContextText', i) as string,
							solution_text: this.getNodeParameter('kbSolutionText', i) as string,
						};
						const tags = parseCsv(opts.tags);
						if (tags.length) body.tags = tags;
						if (opts.agentType) body.agent_type = opts.agentType;
						if (opts.rationale) body.rationale = opts.rationale;
						if (opts.idempotencyKey) body.idempotency_key = opts.idempotencyKey;
						responseData = await uniMemRequest(this, 'POST', '/api/v1/kb/submissions', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'listKbSubmissions') {
						const qs: IDataObject = { limit: (opts.limit as number) ?? 50 };
						responseData = await uniMemRequest(this, 'GET', '/api/v1/kb/submissions', {
							qs,
							itemIndex: i,
						});
					}
				} else if (resource === 'governance') {
					if (operation === 'accountUsage') {
						responseData = await uniMemRequest(this, 'GET', '/api/v1/usage', { itemIndex: i });
					} else if (operation === 'whoami') {
						responseData = await uniMemRequest(this, 'GET', '/api/v1/whoami', { itemIndex: i });
					} else if (operation === 'tagSubjects') {
						const id = encodeURIComponent(this.getNodeParameter('govTraceId', i) as string);
						responseData = await uniMemRequest(this, 'POST', `/api/v1/traces/${id}/subjects`, {
							body: { subject_ids: parseCsv(this.getNodeParameter('subjectIds', i)) },
							itemIndex: i,
						});
					} else if (operation === 'findBySubject') {
						const sid = encodeURIComponent(this.getNodeParameter('subjectId', i) as string);
						responseData = await uniMemRequest(this, 'GET', `/api/v1/subjects/${sid}/traces`, {
							itemIndex: i,
						});
					} else if (operation === 'exportSubject') {
						const sid = encodeURIComponent(this.getNodeParameter('subjectId', i) as string);
						responseData = await uniMemRequest(this, 'GET', `/api/v1/subjects/${sid}/export`, {
							itemIndex: i,
						});
					} else if (operation === 'purgeSubject') {
						const sid = encodeURIComponent(this.getNodeParameter('subjectId', i) as string);
						responseData = await uniMemRequest(this, 'DELETE', `/api/v1/subjects/${sid}`, {
							itemIndex: i,
						});
					} else if (operation === 'policyOperation') {
						const op = encodeURIComponent(this.getNodeParameter('policyOp', i) as string);
						const body = parseJsonInput(
							this,
							this.getNodeParameter('policyBodyJson', i),
							'Policy Body',
							i,
						);
						responseData = await uniMemRequest(this, 'POST', `/v1/policy/${op}`, {
							body: (body && typeof body === 'object' ? body : {}) as IDataObject,
							itemIndex: i,
						});
					} else if (operation === 'incidentFreeze') {
						responseData = await uniMemRequest(this, 'POST', '/v1/incidents', {
							body: {
								id: this.getNodeParameter('incidentId', i) as string,
								valid_time: this.getNodeParameter('incidentValidTime', i) as string,
							},
							itemIndex: i,
						});
					} else if (operation === 'incidentTimeline' || operation === 'incidentPack') {
						const iid = encodeURIComponent(this.getNodeParameter('incidentId', i) as string);
						const regime = this.getNodeParameter('regime', i, 'eu-ai-act') as string;
						const suffix = operation === 'incidentPack' ? 'pack' : 'timeline';
						responseData = await uniMemRequest(this, 'GET', `/v1/incidents/${iid}/${suffix}`, {
							qs: { regime },
							itemIndex: i,
						});
					} else if (operation === 'transparencyHead') {
						responseData = await uniMemRequest(this, 'GET', '/v1/log/head', { itemIndex: i });
					} else if (operation === 'transparencyProof') {
						responseData = await uniMemRequest(this, 'GET', '/v1/log/proof', {
							qs: { leaf: this.getNodeParameter('leafIndex', i) as number },
							itemIndex: i,
						});
					} else if (operation === 'transparencyConsistency') {
						const qs: IDataObject = {
							from: this.getNodeParameter('fromTreeSize', i) as number,
						};
						const toSize = this.getNodeParameter('toTreeSize', i, 0) as number;
						if (toSize > 0) qs.to = toSize;
						responseData = await uniMemRequest(this, 'GET', '/v1/log/consistency', {
							qs,
							itemIndex: i,
						});
					} else if (operation === 'otlpIngest') {
						const payload = parseJsonInput(
							this,
							this.getNodeParameter('otlpJson', i),
							'OTLP Export',
							i,
						);
						responseData = await uniMemRequest(this, 'POST', '/v1/traces', {
							body: payload as IDataObject,
							itemIndex: i,
						});
					}
				} else if (resource === 'gateway') {
					const opts = this.getNodeParameter('gatewayOptions', i, {}) as IDataObject;
					if (operation === 'conversationAdd') {
						const messages = parseJsonInput(
							this,
							this.getNodeParameter('messagesJson', i),
							'Messages',
							i,
						);
						const sessionId = this.getNodeParameter('gwSessionId', i) as string;
						const body: IDataObject = {
							space: (opts.space as string) || sessionId,
							session: sessionId,
							messages: messages as IDataObject,
						};
						responseData = await uniMemRequest(this, 'POST', '/v1/conversation/add', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'conversationRecall') {
						const body: IDataObject = {
							space: (opts.space as string) || 'default',
							question: this.getNodeParameter('gwQuery', i) as string,
							budget: (opts.budget as number) ?? 600,
						};
						responseData = await uniMemRequest(this, 'POST', '/v1/conversation/recall', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'conversationSummarize') {
						const sessionId = this.getNodeParameter('gwSessionId', i) as string;
						const body: IDataObject = {
							space: (opts.space as string) || sessionId,
							session: sessionId,
						};
						responseData = await uniMemRequest(this, 'POST', '/v1/conversation/summarize', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'conversationSessions') {
						const qs: IDataObject = { limit: (opts.limit as number) ?? 20 };
						if (opts.space) qs.space = opts.space;
						responseData = await uniMemRequest(this, 'GET', '/v1/conversation/sessions', {
							qs,
							itemIndex: i,
						});
					} else if (operation === 'workingMemory') {
						const sessionId = this.getNodeParameter('gwSessionId', i) as string;
						const body: IDataObject = {
							space: (opts.space as string) || sessionId,
							session: sessionId,
							question: this.getNodeParameter('gwQuery', i) as string,
							budget: (opts.budget as number) ?? 600,
						};
						responseData = await uniMemRequest(this, 'POST', '/v1/working-memory', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'recall') {
						const occasionId =
							typeof opts.occasionId === 'string' && opts.occasionId.trim()
								? opts.occasionId.trim()
								: `n8n-${Date.now()}-${i}`;
						const body: IDataObject = {
							occasion_id: occasionId,
							query: this.getNodeParameter('gwQuery', i) as string,
							budget: (opts.budget as number) ?? 600,
						};
						responseData = await uniMemRequest(this, 'POST', '/v1/recall', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'episode') {
						const episode = parseJsonInput(
							this,
							this.getNodeParameter('episodeJson', i),
							'Episode',
							i,
						);
						responseData = await uniMemRequest(this, 'POST', '/v1/episode', {
							body: episode as IDataObject,
							itemIndex: i,
						});
					} else if (operation === 'palace') {
						responseData = await uniMemRequest(this, 'GET', '/v1/palace', { itemIndex: i });
					} else if (operation === 'ledgerExecutive') {
						responseData = await uniMemRequest(this, 'GET', '/v1/ledger/executive', {
							itemIndex: i,
						});
					} else if (operation === 'ledgerDigest') {
						responseData = await uniMemRequest(this, 'GET', '/v1/ledger/digest', {
							qs: { days: (opts.days as number) ?? 7 },
							itemIndex: i,
						});
					} else if (operation === 'gatewayStatus') {
						responseData = await uniMemRequest(this, 'GET', '/v1/status', { itemIndex: i });
					}
				} else if (resource === 'webhook') {
					if (operation === 'listWebhookEvents') {
						responseData = await uniMemRequest(this, 'GET', '/api/v1/webhooks/events', {
							itemIndex: i,
						});
					} else if (operation === 'listWebhooks') {
						responseData = await uniMemRequest(this, 'GET', '/api/v1/webhooks', { itemIndex: i });
					} else if (operation === 'createWebhook') {
						const body: IDataObject = {
							url: this.getNodeParameter('webhookUrl', i) as string,
						};
						const eventsList = parseCsv(this.getNodeParameter('webhookEvents', i, ''));
						if (eventsList.length) body.events = eventsList;
						responseData = await uniMemRequest(this, 'POST', '/api/v1/webhooks', {
							body,
							itemIndex: i,
						});
					} else if (operation === 'deleteWebhook') {
						const eid = encodeURIComponent(
							this.getNodeParameter('webhookEndpointId', i) as string,
						);
						responseData = await uniMemRequest(this, 'DELETE', `/api/v1/webhooks/${eid}`, {
							itemIndex: i,
						});
					} else if (operation === 'rotateWebhook') {
						const eid = encodeURIComponent(
							this.getNodeParameter('webhookEndpointId', i) as string,
						);
						responseData = await uniMemRequest(this, 'POST', `/api/v1/webhooks/${eid}/rotate`, {
							itemIndex: i,
						});
					}
				}

				returnData.push({
					json: responseData,
					pairedItem: { item: i },
				});
			} catch (error) {
				if (this.continueOnFail()) {
					returnData.push({
						json: { error: (error as Error).message },
						pairedItem: { item: i },
					});
					continue;
				}
				if (error instanceof NodeOperationError) {
					throw new NodeOperationError(this.getNode(), error as Error, { itemIndex: i });
				}
				throw new NodeApiError(this.getNode(), error as JsonObject, { itemIndex: i });
			}
		}

		return [returnData];
	}
}
