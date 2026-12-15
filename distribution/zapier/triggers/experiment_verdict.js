const { request } = require('../lib/client');

const subscribeHook = async (z, bundle) => {
  return request(z, bundle, {
    method: 'POST',
    path: '/api/v1/webhooks',
    body: {
      url: bundle.targetUrl,
      events: ['experiment.verdict'],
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
  return [
    {
      id: envelope.event_id || data.trace_id || String(Date.now()),
      ...envelope,
    },
  ];
};

const performList = async (z, bundle) => {
  const fleet = await request(z, bundle, {
    method: 'GET',
    path: '/api/v1/outcomes/fleet',
  });
  const verdicts = (fleet.causal && Array.isArray(fleet.causal.verdicts)) ? fleet.causal.verdicts : [];
  if (verdicts.length === 0) {
    return [
      {
        id: 'sample-verdict',
        event_id: 'sample-verdict',
        type: 'experiment.verdict',
        data: {
          trace_id: '11111111-1111-1111-1111-111111111111',
          verdict: 'HELPS',
          effect: 0.18,
          p_value: 0.004,
          n_treated: 42,
          n_control: 40,
          underpowered: false,
        },
      },
    ];
  }
  return verdicts.map((v, idx) => ({
    id: v.trace_id || `verdict-${idx}`,
    event_id: v.trace_id || `verdict-${idx}`,
    type: 'experiment.verdict',
    data: v,
  }));
};

module.exports = {
  key: 'experiment_verdict',
  noun: 'Experiment Verdict',
  display: {
    label: 'New Experiment Verdict',
    description: 'Triggers when a UniMem randomized holdout reaches a statistical verdict (HELPS / HURTS) for a memory.',
  },
  operation: {
    type: 'hook',
    performSubscribe: subscribeHook,
    performUnsubscribe: unsubscribeHook,
    perform: parseHook,
    performList,
    sample: {
      id: '33333333-3333-3333-3333-333333333333',
      event_id: '33333333-3333-3333-3333-333333333333',
      type: 'experiment.verdict',
      created_at: '2026-12-15T00:00:00+00:00',
      data: {
        trace_id: '11111111-1111-1111-1111-111111111111',
        verdict: 'HELPS',
        effect: 0.18,
        p_value: 0.004,
        n_treated: 42,
        n_control: 40,
        underpowered: false,
      },
    },
    outputFields: [
      { key: 'id', label: 'Event ID' },
      { key: 'type', label: 'Event Type' },
      { key: 'data__trace_id', label: 'Trace ID' },
      { key: 'data__verdict', label: 'Verdict' },
      { key: 'data__effect', label: 'Causal Effect' },
      { key: 'data__p_value', label: 'P-Value' },
      { key: 'data__underpowered', label: 'Underpowered' },
    ],
  },
};
