const { request } = require('../lib/client');

const subscribeHook = async (z, bundle) => {
  return request(z, bundle, {
    method: 'POST',
    path: '/api/v1/webhooks',
    body: {
      url: bundle.targetUrl,
      events: ['trace.created'],
    },
  });
};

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

const parseHook = async (z, bundle) => {
  const envelope = bundle.cleanedRequest || {};
  const data = envelope.data || {};
  const result = {
    id: data.trace_id || envelope.event_id || String(Date.now()),
    ...envelope,
  };
  if (bundle.inputData.hydrateTrace !== false && data.trace_id) {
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

const listRecentTraces = async (z, bundle) => {
  const res = await request(z, bundle, {
    method: 'GET',
    path: '/api/v1/traces',
    params: { limit: 10, brief: 'false' },
  });
  const traces = Array.isArray(res.traces) ? res.traces : [];
  return traces.map((trace) => ({
    id: trace.id,
    event_id: trace.id,
    type: 'trace.created',
    created_at: trace.created_at,
    data: {
      trace_id: trace.id,
      agent_type: trace.agent_type || 'general',
      agent_id: trace.agent_id || '',
      n_tags: Array.isArray(trace.tags) ? trace.tags.length : 0,
    },
    trace,
  }));
};

module.exports = {
  key: 'new_trace',
  noun: 'Trace',
  display: {
    label: 'New Trace',
    description: 'Triggers when a new experience trace is contributed to UniMem Hub.',
  },
  operation: {
    type: 'hook',
    inputFields: [
      {
        key: 'hydrateTrace',
        label: 'Include Full Trace Details',
        type: 'boolean',
        default: 'true',
        required: false,
        helpText: 'Fetch the full trace content over the tenant-scoped API when the webhook fires.',
      },
    ],
    performSubscribe: subscribeHook,
    performUnsubscribe: unsubscribeHook,
    perform: parseHook,
    performList: listRecentTraces,
    sample: {
      id: '11111111-1111-1111-1111-111111111111',
      event_id: '22222222-2222-2222-2222-222222222222',
      type: 'trace.created',
      org_id: '00000000-0000-0000-0000-000000000001',
      created_at: '2026-12-15T00:00:00+00:00',
      attempt: 1,
      data: {
        trace_id: '11111111-1111-1111-1111-111111111111',
        agent_type: 'support',
        agent_id: 'agent-1',
        n_tags: 2,
      },
      trace: {
        id: '11111111-1111-1111-1111-111111111111',
        title: 'Example Trace',
        context_text: 'Context',
        solution_text: 'Solution',
        tags: ['support'],
      },
    },
    outputFields: [
      { key: 'id', label: 'Trace ID' },
      { key: 'event_id', label: 'Event ID' },
      { key: 'type', label: 'Event Type' },
      { key: 'created_at', label: 'Created At' },
      { key: 'data__trace_id', label: 'Trace ID' },
      { key: 'data__agent_type', label: 'Agent Type' },
      { key: 'data__agent_id', label: 'Agent ID' },
      { key: 'trace__title', label: 'Trace Title' },
      { key: 'trace__context_text', label: 'Context Text' },
      { key: 'trace__solution_text', label: 'Solution Text' },
    ],
  },
};
