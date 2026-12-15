const { parseCsv, request } = require('./client');

/**
 * Subscribe a Zapier REST hook to UniMem Hub for either fixed events or CSV input events.
 */
const makeSubscribeHook = (fixedEvents) => async (z, bundle) => {
  const events = fixedEvents || parseCsv(bundle.inputData.events);
  const body = { url: bundle.targetUrl };
  if (events.length > 0) {
    body.events = events;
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
  const envelope = bundle.cleanedRequest || {};
  const data = envelope.data || {};
  const fallbackId = envelope.event_id || data.trace_id || String(Date.now());
  const id = preferTraceId && data.trace_id ? data.trace_id : fallbackId;
  const result = { id, ...envelope };
  if (hydrateByDefault && bundle.inputData.hydrateTrace !== false && data.trace_id) {
    try {
      result.trace = await request(z, bundle, {
        method: 'GET',
        path: `/api/v1/traces/${encodeURIComponent(data.trace_id)}`,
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
};
