import type { IDataObject, IExecuteFunctions } from 'n8n-workflow';

import { parseCsv, parseJsonInput, uniMemRequest } from '../GenericFunctions';
import { encodedParam, setIfTruthy } from './common';

export async function executeMarketplace(
	this: IExecuteFunctions,
	operation: string,
	i: number,
): Promise<IDataObject> {
	const opts = this.getNodeParameter('marketplaceOptions', i, {}) as IDataObject;

	switch (operation) {
		case 'searchListings': {
			const qs: IDataObject = { limit: (opts.limit as number) ?? 20 };
			if (opts.query) qs.q = opts.query;
			return uniMemRequest(this, 'GET', '/api/v1/market/listings', { qs, itemIndex: i });
		}
		case 'getListing':
			return uniMemRequest(
				this,
				'GET',
				`/api/v1/market/listings/${encodedParam(this, 'listingId', i)}`,
				{ itemIndex: i },
			);
		case 'withdrawListing':
			return uniMemRequest(
				this,
				'DELETE',
				`/api/v1/market/listings/${encodedParam(this, 'listingId', i)}`,
				{ itemIndex: i },
			);
		case 'uploadListing': {
			const listing = parseJsonInput(
				this,
				this.getNodeParameter('signedListingJson', i),
				'Signed Listing',
				i,
			);
			return uniMemRequest(this, 'POST', '/api/v1/market/listings', {
				body: { listing: listing as IDataObject },
				itemIndex: i,
			});
		}
		case 'registerPublisher': {
			const card = parseJsonInput(
				this,
				this.getNodeParameter('publisherCardJson', i),
				'Publisher Card',
				i,
			);
			return uniMemRequest(this, 'POST', '/api/v1/market/publishers', {
				body: { card: card as IDataObject },
				itemIndex: i,
			});
		}
		case 'getPublisher':
			return uniMemRequest(
				this,
				'GET',
				`/api/v1/market/publishers/${encodedParam(this, 'principalId', i)}`,
				{ itemIndex: i },
			);
		case 'commonsSearch': {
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
			return uniMemRequest(this, 'POST', '/api/v1/commons/search', { body, itemIndex: i });
		}
		case 'commonsOverlap': {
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
			return uniMemRequest(this, 'POST', '/api/v1/commons/overlap', { body, itemIndex: i });
		}
		case 'commonsExport': {
			const qs: IDataObject = {};
			if (opts.limit) qs.limit = opts.limit;
			return uniMemRequest(this, 'GET', '/api/v1/commons/export', { qs, itemIndex: i });
		}
		case 'submitKbEntry': {
			const body: IDataObject = {
				title: this.getNodeParameter('kbTitle', i) as string,
				context_text: this.getNodeParameter('kbContextText', i) as string,
				solution_text: this.getNodeParameter('kbSolutionText', i) as string,
			};
			const tags = parseCsv(opts.tags);
			if (tags.length) body.tags = tags;
			setIfTruthy(body, opts, [
				['agentType', 'agent_type'],
				['rationale', 'rationale'],
				['idempotencyKey', 'idempotency_key'],
			]);
			return uniMemRequest(this, 'POST', '/api/v1/kb/submissions', { body, itemIndex: i });
		}
		case 'listKbSubmissions':
			return uniMemRequest(this, 'GET', '/api/v1/kb/submissions', {
				qs: { limit: (opts.limit as number) ?? 50 },
				itemIndex: i,
			});
		default:
			return {};
	}
}
