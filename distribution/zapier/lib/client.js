const normalizeBaseUrl = (raw) => {
  const trimmed = String(raw || '').trim();
  let end = trimmed.length;
  while (end > 0 && trimmed.charCodeAt(end - 1) === 47) {
    end -= 1;
  }
  const url = trimmed.slice(0, end);
  if (!url) {
    throw new Error('UniMem Base URL is required');
  }
  return url;
};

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

const request = async (z, bundle, { method = 'GET', path, params, body }) => {
  const url = `${normalizeBaseUrl(bundle.authData.baseUrl)}${path.startsWith('/') ? path : `/${path}`}`;
  const options = { method, url };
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
    requestConfig.headers = requestConfig.headers || {};
    requestConfig.headers.Authorization = `Bearer ${bundle.authData.apiKey}`;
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
    const retryAfter = Number.parseInt(response.getHeader('Retry-After') || '1', 10);
    throw new z.errors.ThrottledError(`UniMem rate limited: ${detail}`, Number.isFinite(retryAfter) ? retryAfter : 1);
  }
  throw new z.errors.Error(String(detail), String(code), response.status);
};

module.exports = {
  normalizeBaseUrl,
  parseCsv,
  parseJson,
  request,
  attachAuthHeader,
  handleApiError,
};
