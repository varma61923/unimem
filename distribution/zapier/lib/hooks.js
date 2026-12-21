const crypto = require('crypto');

const { encodePathSegment, parseCsv, request } = require('./client');

const SIGNATURE_TOLERANCE_SECONDS = 300;

const headerValue = (headers, wanted) => {
  const source = headers || {};
  for (const [name, value] of Object.entries(source)) {
    const normalized = name.toLowerCase().replace(/^http-/, '');
    if (normalized === wanted.toLowerCase()) {
      return String(value || '');
    }
  }
  return '';
};

const timingSafeEqualText = (left, right) => {
  const leftBuffer = Buffer.from(left, 'utf8');
  const rightBuffer = Buffer.from(right, 'utf8');
  return leftBuffer.length === rightBuffer.length && crypto.timingSafeEqual(leftBuffer, rightBuffer);
};

/**
 * Verify Hub's exact signed bytes before trusting a REST hook payload.
 *
 * Zapier retains the complete object returned by performSubscribe in
 * bundle.subscribeData, including the one-time endpoint secret UniMem returns.
 */
const verifyWebhookSignature = (bundle) => {
  const secret = bundle.subscribeData && bundle.subscribeData.secret;
  if (!secret) {
    throw new Error('UniMem webhook signing secret is missing; turn the Zap off and back on to resubscribe');
  }
  const rawRequest = bundle.rawRequest || {};
  const body = rawRequest.content;
  if (typeof body !== 'string') {
    throw new Error('UniMem webhook signature cannot be verified because the exact raw request body is unavailable');
  }
  const rawHeaders = rawRequest.headers && Object.keys(rawRequest.headers).length > 0
    ? rawRequest.headers
    : (bundle.cleanedRequest || {}).headers;
  const header = headerValue(rawHeaders, 'x-unimem-signature');
  const parts = {};
  for (const piece of header.split(',')) {
    const idx = piece.indexOf('=');
    if (idx > 0) {
      parts[piece.slice(0, idx).trim()] = piece.slice(idx + 1).trim();
    }
  }
  const rawTimestamp = parts.t || '';
  const timestamp = /^\d+$/.test(rawTimestamp) ? Number.parseInt(rawTimestamp, 10) : Number.NaN;
  const sent = parts.v1 || '';
  if (!Number.isSafeInteger(timestamp) || Math.abs(Math.floor(Date.now() / 1000) - timestamp) > SIGNATURE_TOLERANCE_SECONDS) {
    throw new Error('UniMem webhook signature timestamp is missing or outside the replay tolerance');
  }
  const expected = crypto
    .createHmac('sha256', String(secret))
    .update(`${timestamp}.${body}`, 'utf8')
    .digest('hex');
  if (!sent || !timingSafeEqualText(sent, expected)) {
    throw new Error('Invalid UniMem webhook signature');
  }
};

/**
 * Subscribe a Zapier REST hook to UniMem Hub for either fixed events or CSV input events.
 */
const sameEventSet = (left, right) => {
  const normalize = (value) => [...new Set((Array.isArray(value) ? value : []).map((item) => String(item)))].sort();
  const a = normalize(left);
  const b = normalize(right);
  return a.length === b.length && a.every((item, index) => item === b[index]);
};

const makeSubscribeHook = (fixedEvents) => async (z, bundle) => {
  const selectedEvents = fixedEvents || parseCsv(bundle.inputData.events);
  let desiredEvents = selectedEvents;
  if (desiredEvents.length === 0) {
    const catalog = await request(z, bundle, { method: 'GET', path: '/api/v1/webhooks/events' });
    desiredEvents = (Array.isArray(catalog.events) ? catalog.events : [])
      .map((event) => event && event.name)
      .filter(Boolean)
      .sort();
  }

  const existing = await request(z, bundle, {
    method: 'GET',
    path: '/api/v1/webhooks',
    params: { url: bundle.targetUrl },
  });
  const candidates = (Array.isArray(existing.webhooks) ? existing.webhooks : []).filter(
    (endpoint) => endpoint && endpoint.matches_url === true && typeof endpoint.id === 'string',
  );
  const match =
    candidates.find((endpoint) => sameEventSet(endpoint.events, desiredEvents)) ||
    candidates.find((endpoint) => endpoint.enabled === true) ||
    candidates[0];
  if (match && desiredEvents.length > 0) {
    const patch = {};
    if (!sameEventSet(match.events, desiredEvents)) {
      patch.events = desiredEvents;
    }
    if (match.enabled !== true) {
      patch.enabled = true;
    }
    let summary = match;
    if (Object.keys(patch).length > 0) {
      summary = await request(z, bundle, {
        method: 'PATCH',
        path: `/api/v1/webhooks/${encodeURIComponent(match.id)}`,
        body: patch,
      });
    }
    const rotated = await request(z, bundle, {
      method: 'POST',
      path: `/api/v1/webhooks/${encodeURIComponent(match.id)}/rotate`,
    });
    if (!rotated.secret) {
      throw new Error('UniMem Hub did not return a rotated webhook signing secret');
    }
    return { ...summary, id: match.id, secret: rotated.secret };
  }

  const body = { url: bundle.targetUrl };
  if (selectedEvents.length > 0) {
    body.events = selectedEvents;
  }
  return request(z, bundle, {
    method: 'POST',
    path: '/api/v1/webhooks',
    body,
  });
};

/**
 * Unsubscribe a Zapier REST hook from UniMem Hub when a Zap is turned off.
 */
const unsubscribeHook = async (z, bundle) => {
  const id = bundle.subscribeData && bundle.subscribeData.id;
  if (!id) {
    return { deleted: true };
  }
  return request(z, bundle, {
    method: 'DELETE',
    path: `/api/v1/webhooks/${encodeURIComponent(id)}`,
  });
};

/**
 * Normalize an incoming signed webhook envelope and optionally hydrate referenced traces.
 */
const makeWebhookParser = ({ hydrateByDefault = false, preferTraceId = false } = {}) => async (z, bundle) => {
  verifyWebhookSignature(bundle);
  const envelope = bundle.cleanedRequest || {};
  const data = envelope.data || {};
  const fallbackId = envelope.event_id || data.trace_id || String(Date.now());
  const id = preferTraceId && data.trace_id ? data.trace_id : fallbackId;
  const result = { id, ...envelope };
  if (hydrateByDefault && bundle.inputData.hydrateTrace !== false && data.trace_id) {
    try {
      result.trace = await request(z, bundle, {
        method: 'GET',
        path: `/api/v1/traces/${encodePathSegment(data.trace_id, 'trace_id')}`,
      });
    } catch (_err) {
      // Trace may be quarantined or deleted; still deliver event metadata.
    }
  }
  return [result];
};

module.exports = {
  makeSubscribeHook,
  unsubscribeHook,
  makeWebhookParser,
  verifyWebhookSignature,
};
