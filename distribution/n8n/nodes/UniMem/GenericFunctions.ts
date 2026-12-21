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

const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '::1']);

function isLinkLocalOrMetadata(hostname: string): boolean {
	const host = hostname.toLowerCase().replace(/^\[|\]$/g, '');
	const mappedHex = /^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/.exec(host);
	const mappedDotted = /^::ffff:(\d{1,3}(?:\.\d{1,3}){3})$/.exec(host);
	const v4 = mappedHex
		? [
				parseInt(mappedHex[1], 16) >> 8,
				parseInt(mappedHex[1], 16) & 255,
				parseInt(mappedHex[2], 16) >> 8,
				parseInt(mappedHex[2], 16) & 255,
			].join('.')
		: mappedDotted
			? mappedDotted[1]
			: host;
	if (/^169\.254\.\d{1,3}\.\d{1,3}$/.test(v4)) return true;
	if (/^fe[89ab][0-9a-f]:/.test(host)) return true;
	return host === 'fd00:ec2::254';
}

function hostnameOf(parsed: URL): string {
	return parsed.hostname.toLowerCase().replace(/^\[|\]$/g, '');
}

export function parseBaseUrl(rawUrl: string): URL {
	const trimmed = rawUrl.trim();
	if (!trimmed) {
		throw new Error('UniMem Base URL must not be empty');
	}
	if (/\s/.test(trimmed)) {
		throw new Error('UniMem Base URL must not contain whitespace');
	}
	let parsed: URL | undefined;
	try {
		parsed = new URL(trimmed);
	} catch {
		parsed = undefined;
	}
	if (!parsed) {
		throw new Error('UniMem Base URL must be a valid http:// or https:// URL');
	}
	const host = hostnameOf(parsed);
	if ((parsed.protocol !== 'https:' && parsed.protocol !== 'http:') || !host) {
		throw new Error('UniMem Base URL must use http:// or https://');
	}
	if (parsed.username || parsed.password) {
		throw new Error('UniMem Base URL must not contain embedded credentials');
	}
	if (parsed.search || parsed.hash) {
		throw new Error('UniMem Base URL must not contain a query string or fragment');
	}
	if (parsed.protocol === 'http:' && !LOOPBACK_HOSTS.has(host)) {
		throw new Error('Remote UniMem URLs must use https://; plaintext http:// is restricted to loopback');
	}
	if (isLinkLocalOrMetadata(host)) {
		throw new Error('Refusing to send UniMem credentials to a link-local or cloud-metadata address');
	}
	return parsed;
}

export function formatBaseUrl(parsed: URL): string {
	let path = parsed.pathname;
	let end = path.length;
	while (end > 0 && path.charCodeAt(end - 1) === 47) {
		end -= 1;
	}
	path = end === path.length ? path : path.slice(0, end);
	return `${parsed.origin}${path}`;
}

export function normalizeBaseUrl(rawUrl: string): string {
	return formatBaseUrl(parseBaseUrl(rawUrl));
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

const SHARED_MEMORY_OPERATIONS = new Set([
	'turn',
	'profile',
	'record-put',
	'record-search',
	'record-forget',
	'record-reap-due',
]);

const HUB_BARE_V1_PREFIXES = [
	'/v1/attestation',
	'/v1/evidence',
	'/v1/incidents',
	'/v1/log',
	'/v1/policy',
	'/v1/traces',
];

export function deploymentPathError(path: string, mode: string | undefined): string | undefined {
	const normalizedMode = mode || 'hub';
	const sharedMemory =
		path.startsWith('/v1/memory/') && SHARED_MEMORY_OPERATIONS.has(path.slice('/v1/memory/'.length));
	const shared = sharedMemory || path.startsWith('/v1/learning/');
	const hubOnly =
		path.startsWith('/api/v1/') || HUB_BARE_V1_PREFIXES.some((prefix) => path === prefix || path.startsWith(`${prefix}/`));
	const gatewayOnly = path.startsWith('/v1/') && !shared && !hubOnly;
	if (normalizedMode === 'gateway' && hubOnly) {
		return `${path} is available only on UniMem Hub; these credentials are configured for a Local Gateway`;
	}
	if (normalizedMode === 'hub' && gatewayOnly) {
		return `${path} is available only on a UniMem Local Gateway; these credentials are configured for Hub`;
	}
	return undefined;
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
	const deploymentError = deploymentPathError(path, credentials.deploymentMode);
	if (deploymentError) {
		throw new NodeOperationError(context.getNode(), deploymentError, { itemIndex: options.itemIndex });
	}
	let parsedBase: URL;
	try {
		parsedBase = parseBaseUrl(credentials.baseUrl);
	} catch (error) {
		throw new NodeOperationError(context.getNode(), error instanceof Error ? error.message : String(error), {
			itemIndex: options.itemIndex,
		});
	}
	const url = `${formatBaseUrl(parsedBase)}${path.startsWith('/') ? path : `/${path}`}`;
	if (typeof context.helpers.getSecureEgressFilter === 'function') {
		const egressValidation = await context.helpers.getSecureEgressFilter('enforced').validateUrl(url);
		if (!egressValidation.ok) {
			throw new NodeOperationError(context.getNode(), egressValidation.error.message, {
				itemIndex: options.itemIndex,
			});
		}
	}
	const requestOptions: IHttpRequestOptions = {
		method,
		url,
		json: true,
		arrayFormat: 'repeat',
		disableFollowRedirect: true,
		timeout: 30_000,
		maxResponseBodyBytes: 8 * 1024 * 1024,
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
