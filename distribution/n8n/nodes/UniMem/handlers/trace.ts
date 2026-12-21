import type { IDataObject, IExecuteFunctions } from 'n8n-workflow';

import { parseCsv, uniMemRequest } from '../GenericFunctions';
import { encodedParam, optionalJsonObject, requireJsonArray, setIfTruthy } from './common';

export async function executeTrace(
	this: IExecuteFunctions,
	operation: string,
	i: number,
): Promise<IDataObject> {
	const extra = this.getNodeParameter('traceAdditionalFields', i, {}) as IDataObject;

	switch (operation) {
		case 'contribute': {
			const body: IDataObject = {
				title: this.getNodeParameter('title', i) as string,
				context_text: this.getNodeParameter('contextText', i) as string,
				solution_text: this.getNodeParameter('solutionText', i) as string,
			};
			setIfTruthy(body, extra, [
				['agentType', 'agent_type'],
				['agentId', 'agent_id'],
				['idempotencyKey', 'idempotency_key'],
				['validFrom', 'valid_from'],
				['validUntil', 'valid_until'],
			]);
			const tags = parseCsv(extra.tags);
			if (tags.length) body.tags = tags;
			const scopes = parseCsv(extra.scopes);
			if (scopes.length) body.scopes = scopes;
			const outcome = optionalJsonObject(this, extra.outcomeJson, 'Outcome', i);
			if (outcome) body.outcome = outcome;
			return uniMemRequest(this, 'POST', '/api/v1/traces', { body, itemIndex: i });
		}
		case 'search': {
			const body: IDataObject = {
				q: this.getNodeParameter('traceQuery', i) as string,
				limit: (extra.limit as number) ?? 10,
			};
			setIfTruthy(body, extra, [
				['scope', 'scope'],
				['asOf', 'as_of'],
			]);
			return uniMemRequest(this, 'POST', '/api/v1/traces/search', { body, itemIndex: i });
		}
		case 'list': {
			const qs: IDataObject = {
				limit: (extra.limit as number) ?? 20,
				offset: (extra.offset as number) ?? 0,
				brief: Boolean(extra.brief),
			};
			setIfTruthy(qs, extra, [
				['listQuery', 'q'],
				['scope', 'scope'],
				['asOf', 'as_of'],
			]);
			const tags = parseCsv(extra.tags);
			if (tags.length) qs.tags = tags;
			return uniMemRequest(this, 'GET', '/api/v1/traces', { qs, itemIndex: i });
		}
		case 'get':
			return uniMemRequest(this, 'GET', `/api/v1/traces/${encodedParam(this, 'traceId', i)}`, {
				itemIndex: i,
			});
		case 'amend': {
			const id = encodedParam(this, 'traceId', i);
			const body: IDataObject = {};
			setIfTruthy(body, extra, [
				['amendTitle', 'title'],
				['amendContextText', 'context_text'],
				['amendSolutionText', 'solution_text'],
				['idempotencyKey', 'idempotency_key'],
			]);
			if (Object.prototype.hasOwnProperty.call(extra, 'tags') && typeof extra.tags === 'string') {
				body.tags = parseCsv(extra.tags);
			}
			const outcome = optionalJsonObject(this, extra.outcomeJson, 'Outcome', i);
			if (outcome) body.outcome = outcome;
			return uniMemRequest(this, 'POST', `/api/v1/traces/${id}/amend`, { body, itemIndex: i });
		}
		case 'vote': {
			const id = encodedParam(this, 'traceId', i);
			const body: IDataObject = { vote: this.getNodeParameter('voteType', i) as string };
			setIfTruthy(body, extra, [
				['feedbackTag', 'feedback_tag'],
				['feedbackText', 'feedback_text'],
			]);
			return uniMemRequest(this, 'POST', `/api/v1/traces/${id}/vote`, { body, itemIndex: i });
		}
		case 'delete':
			return uniMemRequest(
				this,
				'DELETE',
				`/api/v1/traces/${encodedParam(this, 'traceId', i)}`,
				{ itemIndex: i },
			);
		case 'batchContribute': {
			const traces = requireJsonArray(
				this,
				this.getNodeParameter('tracesBatchJson', i),
				'Traces',
				i,
			);
			return uniMemRequest(this, 'POST', '/api/v1/traces/batch', {
				body: { traces },
				itemIndex: i,
			});
		}
		case 'contentSearch':
			return uniMemRequest(this, 'POST', '/api/v1/traces/content-search', {
				body: {
					pattern: this.getNodeParameter('pattern', i) as string,
					regex: Boolean(extra.regex),
					limit: (extra.limit as number) ?? 100,
				},
				itemIndex: i,
			});
		case 'listTags':
			return uniMemRequest(this, 'GET', '/api/v1/tags', { itemIndex: i });
		default:
			return {};
	}
}
