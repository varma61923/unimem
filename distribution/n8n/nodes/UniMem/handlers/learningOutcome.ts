import type { IDataObject, IExecuteFunctions } from 'n8n-workflow';
import { NodeOperationError } from 'n8n-workflow';

import { parseCsv, parseJsonInput, uniMemRequest } from '../GenericFunctions';
import { buildContextList, requireJsonObject, setIfTruthy } from './common';

export async function executeLearning(
	this: IExecuteFunctions,
	operation: string,
	i: number,
): Promise<IDataObject> {
	const context = buildContextList(this.getNodeParameter('learningContext', i, ''));
	const opts = this.getNodeParameter('learningOptions', i, {}) as IDataObject;

	switch (operation) {
		case 'capabilities':
			return uniMemRequest(this, 'GET', '/v1/learning/capabilities', { itemIndex: i });
		case 'status': {
			const qs: IDataObject = {};
			if (opts.optionalExperimentId) qs.experiment_id = opts.optionalExperimentId;
			if (context) qs.context = context;
			return uniMemRequest(this, 'GET', '/v1/learning/status', { qs, itemIndex: i });
		}
		case 'configure': {
			const body: IDataObject = {
				mode: this.getNodeParameter('learningMode', i) as string,
				holdout_rate: (opts.holdoutRate as number) ?? 0.5,
				min_arm: (opts.minArm as number) ?? 10,
			};
			const utility = parseJsonInput(this, opts.utilityJson, 'Utility', i);
			if (utility !== undefined) {
				if (!utility || typeof utility !== 'object' || Array.isArray(utility)) {
					throw new NodeOperationError(this.getNode(), 'Utility must be a JSON object', { itemIndex: i });
				}
				body.utility = utility as IDataObject;
			}
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/learning/configure', { body, itemIndex: i });
		}
		case 'assign': {
			const memoryIds = parseCsv(this.getNodeParameter('memoryIds', i));
			if (!memoryIds.length) {
				throw new NodeOperationError(this.getNode(), 'At least one memory ID is required for assignment', {
					itemIndex: i,
				});
			}
			const body: IDataObject = {
				occasion_id: this.getNodeParameter('learningOccasionId', i) as string,
				memory_ids: memoryIds,
			};
			setIfTruthy(body, opts, [
				['taskContext', 'task_context'],
				['optionalExperimentId', 'experiment_id'],
			]);
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/learning/assign', { body, itemIndex: i });
		}
		case 'delivery':
		case 'learningOutcome': {
			const body: IDataObject = {
				occasion_id: this.getNodeParameter('learningOccasionId', i) as string,
			};
			if (opts.optionalExperimentId) body.experiment_id = opts.optionalExperimentId;
			if (operation === 'delivery') {
				body.memory_ids = parseCsv(this.getNodeParameter('deliveredMemoryIds', i));
			} else {
				const outcomeType = this.getNodeParameter('learningOutcomeType', i, 'succeeded') as string;
				if (outcomeType === 'reward') {
					body.reward = this.getNodeParameter('learningReward', i) as number;
				} else if (outcomeType === 'metrics') {
					const metrics = requireJsonObject(
						this,
						this.getNodeParameter('learningMetricsJson', i),
						'Metrics',
						i,
					);
					if (!Object.keys(metrics).length) {
						throw new NodeOperationError(this.getNode(), 'Metrics must be a non-empty JSON object', {
							itemIndex: i,
						});
					}
					body.metrics = metrics;
				} else {
					body.succeeded = this.getNodeParameter('learningSucceeded', i) as boolean;
				}
			}
			if (context) body.context = context;
			const path = operation === 'delivery' ? '/v1/learning/delivery' : '/v1/learning/outcome';
			return uniMemRequest(this, 'POST', path, { body, itemIndex: i });
		}
		case 'run': {
			const body: IDataObject = { experiment_id: this.getNodeParameter('experimentId', i) as string };
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/learning/run', { body, itemIndex: i });
		}
		case 'rollback': {
			const body: IDataObject = {
				experiment_id: this.getNodeParameter('experimentId', i) as string,
				reason: this.getNodeParameter('rollbackReason', i) as string,
			};
			if (typeof opts.decisionRevision === 'number' && opts.decisionRevision >= 0) {
				body.decision_revision = opts.decisionRevision;
			}
			if (context) body.context = context;
			return uniMemRequest(this, 'POST', '/v1/learning/rollback', { body, itemIndex: i });
		}
		default:
			return {};
	}
}

export async function executeOutcome(
	this: IExecuteFunctions,
	operation: string,
	i: number,
): Promise<IDataObject> {
	const opts = this.getNodeParameter('outcomeOptions', i, {}) as IDataObject;

	switch (operation) {
		case 'holdoutAssign': {
			const body: IDataObject = {
				occasion_id: this.getNodeParameter('outcomeOccasionId', i) as string,
				trace_ids: parseCsv(this.getNodeParameter('traceIds', i)),
			};
			const pinned = parseCsv(opts.pinnedIds);
			if (pinned.length) body.pinned = pinned;
			return uniMemRequest(this, 'POST', '/api/v1/holdout/assign', { body, itemIndex: i });
		}
		case 'recordOutcome':
			return uniMemRequest(this, 'POST', '/api/v1/outcomes', {
				body: {
					occasion_id: this.getNodeParameter('outcomeOccasionId', i) as string,
					succeeded: this.getNodeParameter('occasionSucceeded', i) as boolean,
				},
				itemIndex: i,
			});
		case 'fleetOutcomes': {
			const qs: IDataObject = {};
			if (opts.agentType) qs.agent_type = opts.agentType;
			return uniMemRequest(this, 'GET', '/api/v1/outcomes/fleet', { qs, itemIndex: i });
		}
		case 'workingSet': {
			const qs: IDataObject = {};
			if (opts.budgetChars) qs.budget_chars = opts.budgetChars;
			return uniMemRequest(this, 'GET', '/api/v1/working-set', { qs, itemIndex: i });
		}
		case 'valueDelivered': {
			const qs: IDataObject = {};
			if (typeof opts.valuePerOccasion === 'number' && opts.valuePerOccasion >= 0) {
				qs.value_per_occasion = opts.valuePerOccasion;
			}
			return uniMemRequest(this, 'GET', '/api/v1/value', { qs, itemIndex: i });
		}
		default:
			return {};
	}
}
