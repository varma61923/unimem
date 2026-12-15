import type {
	IDataObject,
	IExecuteFunctions,
	IHookFunctions,
	IHttpRequestMethods,
	IHttpRequestOptions,
	ISupplyDataFunctions,
	IWebhookFunctions,
	JsonObject,
} from 'n8n-workflow';
import { NodeApiError, NodeOperationError } from 'n8n-workflow';

export type UniMemContextFunctions =
	| IExecuteFunctions
	| IHookFunctions
	| IWebhookFunctions
	| ISupplyDataFunctions;

export interface UniMemCredentials {
	deploymentMode?: 'hub' | 'gateway';
	baseUrl: string;
	apiKey: string;
}

export function normalizeBaseUrl(rawUrl: string): string {
	const raw = rawUrl.trim();
	let end = raw.length;
	while (end > 0 && raw.charCodeAt(end - 1) === 47) {
		end -= 1;
	}
	const trimmed = raw.slice(0, end);
	if (!trimmed) {
		throw new Error('UniMem Base URL must not be empty');
	}
	return trimmed;
}

export function parseCsv(raw: unknown): string[] {
	if (Array.isArray(raw)) {
		return raw.map((v) => String(v).trim()).filter(Boolean);
	}
	if (typeof raw !== 'string') {
		return [];
	}
	return raw
		.split(',')
		.map((part) => part.trim())
		.filter(Boolean);
}

export function parseJsonInput(
	context: IExecuteFunctions,
	raw: unknown,
	fieldName: string,
	itemIndex: number,
): unknown {
	if (raw === undefined || raw === null || raw === '') {
		return undefined;
	}
	if (typeof raw === 'object') {
		return raw;
	}
	if (typeof raw === 'string') {
		const trimmed = raw.trim();
		if (!trimmed) {
			return undefined;
		}
		try {
			return JSON.parse(trimmed);
		} catch (error) {
			throw new NodeOperationError(
				context.getNode(),
				`Field "${fieldName}" must be valid JSON: ${(error as Error).message}`,
				{ itemIndex },
			);
		}
	}
	throw new NodeOperationError(context.getNode(), `Field "${fieldName}" must be valid JSON`, {
		itemIndex,
	});
}

export async function uniMemRequest(
	context: UniMemContextFunctions,
	method: IHttpRequestMethods,
	path: string,
	options: {
		body?: IDataObject | string;
		qs?: IDataObject;
		headers?: IDataObject;
		itemIndex?: number;
	} = {},
): Promise<IDataObject> {
	const credentials = (await context.getCredentials('uniMemApi')) as unknown as UniMemCredentials;
	const baseUrl = normalizeBaseUrl(credentials.baseUrl);
	const requestOptions: IHttpRequestOptions = {
		method,
		url: `${baseUrl}${path.startsWith('/') ? path : `/${path}`}`,
		json: true,
	};
	if (options.body !== undefined) {
		requestOptions.body = options.body;
	}
	if (options.qs && Object.keys(options.qs).length > 0) {
		requestOptions.qs = options.qs;
	}
	if (options.headers && Object.keys(options.headers).length > 0) {
		requestOptions.headers = options.headers;
	}
	try {
		const response = await context.helpers.httpRequestWithAuthentication.call(
			context,
			'uniMemApi',
			requestOptions,
		);
		if (response !== null && typeof response === 'object' && !Array.isArray(response)) {
			return response as IDataObject;
		}
		return { result: response as IDataObject };
	} catch (error) {
		throw new NodeApiError(context.getNode(), error as JsonObject, {
			itemIndex: options.itemIndex,
		});
	}
}
