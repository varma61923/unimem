const dnsLookup = require('node:dns').lookup;
const dns = require('node:dns').promises;
const http = require('node:http');
const https = require('node:https');
const net = require('node:net');

const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '::1']);

const parseIpv6Groups = (rawHost) => {
  const cleaned = String(rawHost || '').toLowerCase().replace(/^\[|\]$/g, '').split('%', 1)[0];
  if (!cleaned.includes(':')) return null;
  let working = cleaned;
  const lastColon = working.lastIndexOf(':');
  const tail = working.slice(lastColon + 1);
  if (tail.includes('.')) {
    const octets = tail.split('.');
    if (octets.length !== 4 || octets.some((o) => !/^\d{1,3}$/.test(o) || Number(o) > 255)) return null;
    const n = octets.map(Number);
    working = `${working.slice(0, lastColon + 1)}${((n[0] << 8) | n[1]).toString(16)}:${((n[2] << 8) | n[3]).toString(16)}`;
  }
  const halves = working.split('::');
  if (halves.length > 2) return null;
  const left = halves[0] ? halves[0].split(':') : [];
  const right = halves.length === 2 && halves[1] ? halves[1].split(':') : [];
  if (halves.length === 1 && left.length !== 8) return null;
  const missing = 8 - left.length - right.length;
  if (missing < 0) return null;
  const parts = halves.length === 2 ? [...left, ...new Array(missing).fill('0'), ...right] : left;
  if (parts.length !== 8 || parts.some((p) => !/^[0-9a-f]{1,4}$/.test(p))) return null;
  return parts.map((p) => parseInt(p, 16));
};

const isLinkLocalOrMetadataV4 = (a, b) => a === 169 && b === 254;

const isLinkLocalOrMetadata = (hostname) => {
  const host = String(hostname || '').toLowerCase().replace(/^\[|\]$/g, '').split('%', 1)[0];
  const v4Match = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (v4Match) return isLinkLocalOrMetadataV4(Number(v4Match[1]), Number(v4Match[2]));
  const groups = parseIpv6Groups(host);
  if (!groups) return false;
  if ((groups[0] & 0xffc0) === 0xfe80) return true;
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
  if (groups[0] === 0x2002) return isLinkLocalOrMetadataV4(groups[1] >> 8, groups[1] & 0xff);
  return false;
};

const encodePathSegment = (raw, fieldName = 'identifier') => {
  const value = typeof raw === 'string' ? raw.trim() : '';
  if (!value || value === '.' || value === '..') {
    throw new Error(`${fieldName} must be a non-empty path segment`);
  }
  return encodeURIComponent(value);
};

const createValidatingLookup = (lookup = dnsLookup) => (hostname, options, callback) => {
  if (typeof options === 'function') {
    callback = options;
    options = {};
  }
  lookup(hostname, { ...(options || {}), all: true }, (error, resolved) => {
    if (error) {
      callback(error);
      return;
    }
    const addresses = (Array.isArray(resolved) ? resolved : [{ address: resolved, family: net.isIP(resolved) }]).filter(
      (entry) => entry && entry.address,
    );
    const blocked = addresses.find((entry) => isLinkLocalOrMetadata(entry.address));
    if (blocked) {
      const refusal = new Error('Refusing to send UniMem credentials to a link-local or cloud-metadata address');
      refusal.code = 'EDISALLOWEDADDRESS';
      callback(refusal);
      return;
    }
    if (addresses.length === 0) {
      const empty = new Error(`UniMem hostname ${hostname} resolved no usable addresses`);
      empty.code = 'ENOTFOUND';
      callback(empty);
      return;
    }
    if (options && options.all) {
      callback(null, addresses);
      return;
    }
    callback(null, addresses[0].address, addresses[0].family);
  });
};

const pinnedLookup = createValidatingLookup();
const pinnedHttpAgent = new http.Agent({ lookup: pinnedLookup, maxSockets: 32 });
const pinnedHttpsAgent = new https.Agent({ lookup: pinnedLookup, maxSockets: 32 });
const pinnedAgentForUrl = (parsedURL) => (parsedURL.protocol === 'https:' ? pinnedHttpsAgent : pinnedHttpAgent);

const parseBaseUrl = (raw) => {
  const trimmed = String(raw || '').trim();
  if (!trimmed) {
    throw new Error('UniMem Base URL is required');
  }
  if (/\s/.test(trimmed)) {
    throw new Error('UniMem Base URL must not contain whitespace');
  }
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch (_err) {
    throw new Error('UniMem Base URL must be a valid http:// or https:// URL');
  }
  const host = parsed.hostname.toLowerCase().replace(/^\[|\]$/g, '');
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
};

const assertSafeBaseUrlResolution = async (parsed) => {
  const host = parsed.hostname.toLowerCase().replace(/^\[|\]$/g, '');
  const addresses = net.isIP(host) ? [{ address: host }] : await dns.lookup(host, { all: true, verbatim: true });
  if (addresses.some((entry) => isLinkLocalOrMetadata(entry.address))) {
    throw new Error('Refusing to send UniMem credentials to a link-local or cloud-metadata address');
  }
};

const formatBaseUrl = (parsed) => {
  let path = parsed.pathname;
  let end = path.length;
  while (end > 0 && path.charCodeAt(end - 1) === 47) {
    end -= 1;
  }
  path = end === path.length ? path : path.slice(0, end);
  return `${parsed.origin}${path}`;
};

const normalizeBaseUrl = (raw) => formatBaseUrl(parseBaseUrl(raw));

const parseCsv = (raw) => {
  if (Array.isArray(raw)) {
    return raw.map((v) => String(v).trim()).filter(Boolean);
  }
  if (!raw || typeof raw !== 'string') {
    return [];
  }
  return raw
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean);
};

const parseJson = (raw, fieldName) => {
  if (raw === undefined || raw === null || raw === '') {
    return undefined;
  }
  if (typeof raw === 'object') {
    return raw;
  }
  try {
    return JSON.parse(String(raw));
  } catch (err) {
    throw new Error(`${fieldName} must be valid JSON: ${err.message}`);
  }
};

const booleanValue = (raw, fieldName = 'boolean field') => {
  if (typeof raw === 'boolean') {
    return raw;
  }
  if (typeof raw === 'string') {
    const normalized = raw.trim().toLowerCase();
    if (['true', '1', 'yes', 'y', 'on'].includes(normalized)) return true;
    if (['false', '0', 'no', 'n', 'off'].includes(normalized)) return false;
  }
  throw new Error(`${fieldName} must be true or false`);
};

const numberValue = (raw, fieldName, fallback = undefined) => {
  if (raw === undefined || raw === null || raw === '') {
    return fallback;
  }
  const value = typeof raw === 'number' ? raw : Number(String(raw).trim());
  if (!Number.isFinite(value)) {
    throw new Error(`${fieldName} must be a finite number`);
  }
  return value;
};

const integerValue = (raw, fieldName, fallback = undefined) => {
  const value = numberValue(raw, fieldName, fallback);
  if (value === undefined) {
    return value;
  }
  if (!Number.isInteger(value)) {
    throw new Error(`${fieldName} must be a whole number`);
  }
  return value;
};

const SHARED_MEMORY_OPERATIONS = new Set([
  'turn',
  'profile',
  'record-put',
  'record-search',
  'record-forget',
  'record-reap-due',
]);

const HUB_BARE_V1_PREFIXES = ['/v1/attestation', '/v1/evidence', '/v1/incidents', '/v1/log', '/v1/policy', '/v1/traces'];

const assertDeploymentSupportsPath = (path, mode) => {
  const normalizedMode = mode || 'hub';
  const sharedMemory =
    path.startsWith('/v1/memory/') && SHARED_MEMORY_OPERATIONS.has(path.slice('/v1/memory/'.length));
  const shared = sharedMemory || path.startsWith('/v1/learning/');
  const hubOnly = path.startsWith('/api/v1/') || HUB_BARE_V1_PREFIXES.some((prefix) => path === prefix || path.startsWith(`${prefix}/`));
  const gatewayOnly = path.startsWith('/v1/') && !shared && !hubOnly;
  if (normalizedMode === 'gateway' && hubOnly) {
    throw new Error(`${path} is available only on UniMem Hub; these credentials are configured for a Local Gateway`);
  }
  if (normalizedMode === 'hub' && gatewayOnly) {
    throw new Error(`${path} is available only on a UniMem Local Gateway; these credentials are configured for Hub`);
  }
};

const request = async (z, bundle, { method = 'GET', path, params, body }) => {
  assertDeploymentSupportsPath(path, bundle.authData && bundle.authData.deploymentMode);
  const parsedBase = parseBaseUrl(bundle.authData && bundle.authData.baseUrl);
  await assertSafeBaseUrlResolution(parsedBase);
  const url = `${formatBaseUrl(parsedBase)}${path.startsWith('/') ? path : `/${path}`}`;
  const options = {
    method,
    url,
    redirect: 'manual',
    agent: pinnedAgentForUrl,
    timeout: 30000,
    size: 8 * 1024 * 1024,
  };
  if (params && Object.keys(params).length > 0) {
    options.params = params;
  }
  if (body !== undefined) {
    options.body = body;
  }
  const response = await z.request(options);
  return response.data !== undefined ? response.data : response.json;
};

const attachAuthHeader = (requestConfig, z, bundle) => {
  if (bundle.authData && bundle.authData.apiKey) {
    let sameOrigin = true;
    if (bundle.authData.baseUrl && requestConfig.url) {
      try {
        sameOrigin = new URL(requestConfig.url).origin === new URL(bundle.authData.baseUrl).origin;
      } catch {
        sameOrigin = false;
      }
    }
    if (sameOrigin) {
      requestConfig.headers = requestConfig.headers || {};
      requestConfig.headers.Authorization = `Bearer ${bundle.authData.apiKey}`;
    }
  }
  if (requestConfig.body !== undefined) {
    requestConfig.headers = requestConfig.headers || {};
    if (!requestConfig.headers['Content-Type']) {
      requestConfig.headers['Content-Type'] = 'application/json';
    }
  }
  return requestConfig;
};

const handleApiError = (response, z) => {
  if (response.status >= 200 && response.status < 300) {
    return response;
  }
  const data = response.data && typeof response.data === 'object' ? response.data : {};
  const errObj = data.error && typeof data.error === 'object' ? data.error : null;
  const code = errObj
    ? errObj.code || `HTTP_${response.status}`
    : typeof data.error === 'string'
      ? data.error
      : `HTTP_${response.status}`;
  const detail =
    data.detail ||
    data.message ||
    (errObj ? errObj.message : typeof data.error === 'string' ? data.error : '') ||
    `HTTP ${response.status}`;
  if (response.status === 401) {
    throw new z.errors.RefreshAuthError(`UniMem authentication failed: ${detail}`);
  }
  if (response.status === 429) {
    const parsed = Number.parseInt(response.getHeader('Retry-After') || '1', 10);
    const retryAfter = Number.isFinite(parsed) ? Math.min(Math.max(parsed, 1), 300) : 1;
    throw new z.errors.ThrottledError(`UniMem rate limited: ${detail}`, retryAfter);
  }
  const err = new z.errors.Error(String(detail), String(code), response.status);
  err.status = response.status;
  throw err;
};

module.exports = {
  normalizeBaseUrl,
  parseBaseUrl,
  assertSafeBaseUrlResolution,
  createValidatingLookup,
  pinnedAgentForUrl,
  encodePathSegment,
  parseCsv,
  parseJson,
  booleanValue,
  numberValue,
  integerValue,
  assertDeploymentSupportsPath,
  request,
  attachAuthHeader,
  handleApiError,
};
