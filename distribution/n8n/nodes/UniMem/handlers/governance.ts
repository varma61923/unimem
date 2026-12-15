import type { IDataObject, IExecuteFunctions } from 'n8n-workflow';

import { parseCsv, parseJsonInput, uniMemRequest } from '../GenericFunctions';
import { encodedParam } from './common';

export async function executeGovernance(
	this: IExecuteFunctions,
	operation: string,
	i: number,
): Promise<IDataObject> {
	switch (operation) {
		case 'accountUsage':
			return uniMemRequest(this, 'GET', '/api/v1/usage', { itemIndex: i });
		case 'whoami':
			return uniMemRequest(this, 'GET', '/api/v1/whoami', { itemIndex: i });
		case 'tagSubjects':
			return uniMemRequest(
				this,
				'POST',
				`/api/v1/traces/${encodedParam(this, 'govTraceId', i)}/subjects`,
				{
					body: { subject_ids: parseCsv(this.getNodeParameter('subjectIds', i)) },
					itemIndex: i,
				},
			);
		case 'findBySubject':
			return uniMemRequest(
				this,
				'GET',
				`/api/v1/subjects/${encodedParam(this, 'subjectId', i)}/traces`,
				{ itemIndex: i },
			);
		case 'exportSubject':
			return uniMemRequest(
				this,
				'GET',
				`/api/v1/subjects/${encodedParam(this, 'subjectId', i)}/export`,
				{ itemIndex: i },
			);
		case 'purgeSubject':
			return uniMemRequest(
				this,
				'DELETE',
				`/api/v1/subjects/${encodedParam(this, 'subjectId', i)}`,
				{ itemIndex: i },
			);
		case 'policyOperation': {
			const op = encodedParam(this, 'policyOp', i);
			const body = parseJsonInput(this, this.getNodeParameter('policyBodyJson', i), 'Policy Body', i);
			return uniMemRequest(this, 'POST', `/v1/policy/${op}`, {
				body: (body && typeof body === 'object' ? body : {}) as IDataObject,
				itemIndex: i,
			});
		}
		case 'incidentFreeze':
			return uniMemRequest(this, 'POST', '/v1/incidents', {
				body: {
					id: this.getNodeParameter('incidentId', i) as string,
					valid_time: this.getNodeParameter('incidentValidTime', i) as string,
				},
				itemIndex: i,
			});
		case 'incidentTimeline':
		case 'incidentPack': {
			const iid = encodedParam(this, 'incidentId', i);
			const regime = this.getNodeParameter('regime', i, 'eu-ai-act') as string;
			const suffix = operation === 'incidentPack' ? 'pack' : 'timeline';
			return uniMemRequest(this, 'GET', `/v1/incidents/${iid}/${suffix}`, {
				qs: { regime },
				itemIndex: i,
			});
		}
		case 'transparencyHead':
			return uniMemRequest(this, 'GET', '/v1/log/head', { itemIndex: i });
		case 'transparencyProof':
			return uniMemRequest(this, 'GET', '/v1/log/proof', {
				qs: { leaf: this.getNodeParameter('leafIndex', i) as number },
				itemIndex: i,
			});
		case 'transparencyConsistency': {
			const qs: IDataObject = { from: this.getNodeParameter('fromTreeSize', i) as number };
			const toSize = this.getNodeParameter('toTreeSize', i, 0) as number;
			if (toSize > 0) qs.to = toSize;
			return uniMemRequest(this, 'GET', '/v1/log/consistency', { qs, itemIndex: i });
		}
		case 'otlpIngest': {
			const payload = parseJsonInput(this, this.getNodeParameter('otlpJson', i), 'OTLP Export', i);
			return uniMemRequest(this, 'POST', '/v1/traces', {
				body: payload as IDataObject,
				itemIndex: i,
			});
		}
		default:
			return {};
	}
}
