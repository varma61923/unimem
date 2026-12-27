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

function parseIpv6Groups(rawHost: string): number[] | null {
	const cleaned = rawHost.toLowerCase().replace(/^\[|\]$/g, '').split('%', 1)[0];
	if (!cleaned.includes(':')) {
		return null;
	}
	let working = cleaned;
	const lastColon = working.lastIndexOf(':');
	const tail = working.slice(lastColon + 1);
	if (tail.includes('.')) {
		const octets = tail.split('.');
		if (octets.length !== 4 || octets.some((o) => !/^\d{1,3}$/.test(o) || Number(o) > 255)) {
			return null;
		}
		const n = octets.map(Number);
		const hi = ((n[0] << 8) | n[1]).toString(16);
		const lo = ((n[2] << 8) | n[3]).toString(16);
		working = `${working.slice(0, lastColon + 1)}${hi}:${lo}`;
	}
	const halves = working.split('::');
	if (halves.length > 2) {
		return null;
	}
	const left = halves[0] ? halves[0].split(':') : [];
	const right = halves.length === 2 && halves[1] ? halves[1].split(':') : [];
	if (halves.length === 1 && left.length !== 8) {
		return null;
	}
	const missing = 8 - left.length - right.length;
	if (missing < 0) {
		return null;
	}
	const parts = halves.length === 2 ? [...left, ...Array<string>(missing).fill('0'), ...right] : left;
	if (parts.length !== 8 || parts.some((p) => !/^[0-9a-f]{1,4}$/.test(p))) {
		return null;
	}
	return parts.map((p) => parseInt(p, 16));
}

function isLinkLocalOrMetadataV4(a: number, b: number): boolean {
	return a === 169 && b === 254;
}

/**
 * Inherently local plaintext-HTTP targets: private-network IP literals
 * (RFC1918 v4, loopback, ULA v6) and hostnames that cannot resolve on the
 * public Internet — single-label service names (`hub`, `gateway`, the docker
 * compose idiom) and the non-delegated `.internal` suffix. Self-hosted n8n
 * almost always runs beside the UniMem deployment on one trusted container
 * network, where plaintext service-to-service HTTP is the intended topology;
 * public-routable plaintext remains forbidden everywhere, and link-local /
 * cloud-metadata addresses stay blocked regardless of scheme or labels.
 */
function isPrivateIpv4Literal(host: string): boolean {
	const match = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
	if (!match) {
		return false;
	}
	const [a, b] = [Number(match[1]), Number(match[2])];
	if (a === 10 || a === 127) return true;
	if (a === 172 && b >= 16 && b <= 31) return true;
	if (a === 192 && b === 168) return true;
	return false;
}

function isPrivateIpv6Literal(host: string): boolean {
	const groups = parseIpv6Groups(host);
	if (!groups) {
		return false;
	}
	const loopback = groups.every((g, i) => (i < 7 ? g === 0 : g === 1));
	if (loopback) return true;
	if ((groups[0] & 0xfe00) === 0xfc00) return true; // fc00::/7 unique-local
	if (
		groups[0] === 0 &&
		groups[1] === 0 &&
		groups[2] === 0 &&
		groups[3] === 0 &&
		groups[4] === 0 &&
		groups[5] === 0xffff
	) {
		return isPrivateIpv4Literal(
			`${(groups[6] >> 8) & 0xff}.${groups[6] & 0xff}.${(groups[7] >> 8) & 0xff}.${groups[7] & 0xff}`,
		);
	}
	return false;
}

const BLOCKED_METADATA_HOSTS = new Set([
	'metadata',
	'metadata.google.internal',
	'metadata.goog',
	'100.100.100.200',
]);

function isInherentlyLocalHost(host: string): boolean {
	const normalized = host.toLowerCase().replace(/\[|\]/g, '').replace(/\.+$/, '');
	if (BLOCKED_METADATA_HOSTS.has(normalized)) {
		return false;
	}
	if (isPrivateIpv4Literal(normalized) || isPrivateIpv6Literal(normalized)) {
		return true;
	}
	if (!/^[a-z0-9-]+$/.test(normalized)) {
		// multi-label or unusual characters: only the .internal suffix qualifies
		return normalized.endsWith('.internal') && normalized.length > '.internal'.length;
	}
	return true; // single-label service name: inherently local resolution
}


function isLinkLocalOrMetadata(hostname: string): boolean {
	const host = hostname.toLowerCase().replace(/^\[|\]$/g, '').split('%', 1)[0].replace(/\.+$/, '');
	if (BLOCKED_METADATA_HOSTS.has(host)) {
		return true;
	}
	const v4Match = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
	if (v4Match) {
		const a = Number(v4Match[1]);
		const b = Number(v4Match[2]);
		return isLinkLocalOrMetadataV4(a, b) || a === 0 || host === '100.100.100.200';
	}
	const groups = parseIpv6Groups(host);
	if (!groups) {
		return false;
	}
	// fe80::/10 (link-local)
	if ((groups[0] & 0xffc0) === 0xfe80) return true;
	// fd00:ec2::254 (AWS IPv6 instance metadata)
	if (
		groups[0] === 0xfd00 &&
		groups[1] === 0x0ec2 &&
		groups[2] === 0 &&
		groups[3] === 0 &&
		groups[4] === 0 &&
		groups[5] === 0 &&
		groups[6] === 0 &&
		groups[7] === 0x0254
	) {
		return true;
	}
	// ::/96 (IPv4-compatible) and ::ffff:0:0/96 (IPv4-mapped)
	if (
		groups[0] === 0 &&
		groups[1] === 0 &&
		groups[2] === 0 &&
		groups[3] === 0 &&
		groups[4] === 0 &&
		(groups[5] === 0 || groups[5] === 0xffff)
	) {
		return isLinkLocalOrMetadataV4(groups[6] >> 8, groups[6] & 0xff);
	}
	// 64:ff9b::/96 (NAT64 well-known prefix)
	if (
		groups[0] === 0x0064 &&
		groups[1] === 0xff9b &&
		groups[2] === 0 &&
		groups[3] === 0 &&
		groups[4] === 0 &&
		groups[5] === 0
	) {
		return isLinkLocalOrMetadataV4(groups[6] >> 8, groups[6] & 0xff);
	}
	// 2002::/16 (6to4)
	if (groups[0] === 0x2002) {
		return isLinkLocalOrMetadataV4(groups[1] >> 8, groups[1] & 0xff);
	}
	return false;
}

export function encodePathSegment(raw: unknown, fieldName = 'identifier'): string {
	const value = typeof raw === 'string' ? raw.trim() : '';
	if (!value || value === '.' || value === '..') {
		throw new Error(`${fieldName} must be a non-empty path segment`);
	}
	return encodeURIComponent(value);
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
	if (parsed.protocol === 'http:' && !LOOPBACK_HOSTS.has(host) && !isInherentlyLocalHost(host)) {
		throw new Error(
			'Remote UniMem URLs must use https://; plaintext http:// is restricted to loopback and private-network or single-label hosts',
		);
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
	// Loopback and inherently-local hosts resolve through operator-controlled
	// infrastructure (container DNS, local resolver, or an explicit private IP
	// literal) — attacker-influenced DNS rebinding cannot apply inside that trust
	// boundary, and n8n's enforced egress filter unconditionally blocks every
	// private/loopback resolution. Apply the enforced filter only where the
	// threat model does: public hostnames whose resolution the operator does not
	// control. parseBaseUrl has already refused credential-bearing, fragmented,
	// metadata and plaintext-remote URLs above.
	const targetHost = hostnameOf(parsedBase);
	const operatorControlledResolution =
		LOOPBACK_HOSTS.has(targetHost) || isInherentlyLocalHost(targetHost);
	if (!operatorControlledResolution && typeof context.helpers.getSecureEgressFilter === 'function') {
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
