const { request } = require('../lib/client');
const { makeSubscribeHook, makeWebhookParser, unsubscribeHook } = require('../lib/hooks');

const performList = async (z, bundle) => {
  const fleet = await request(z, bundle, {
    method: 'GET',
    path: '/api/v1/outcomes/fleet',
  });
  const effects = (fleet.causal && Array.isArray(fleet.causal.effects)) ? fleet.causal.effects : [];
  const verdicts = effects.filter(
    (effect) => effect && ['HELPS', 'HURTS', 'NO_MEASURABLE_EFFECT', 'UNDERPOWERED'].includes(effect.verdict),
  );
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
    data: {
      trace_id: v.trace_id,
      verdict: v.verdict,
      effect: v.effect,
      p_value: v.p_value,
      n_treated: v.n_injected !== undefined ? v.n_injected : v.n_treated,
      n_control: v.n_withheld !== undefined ? v.n_withheld : v.n_control,
      underpowered: v.verdict === 'UNDERPOWERED',
    },
  }));
};

module.exports = {
  key: 'experiment_verdict',
  noun: 'Experiment Verdict',
  display: {
    label: 'New Experiment Verdict',
    description: 'Triggers when a UniMem randomized holdout reaches a statistical verdict for a memory.',
  },
  operation: {
    type: 'hook',
    performSubscribe: makeSubscribeHook(['experiment.verdict']),
    performUnsubscribe: unsubscribeHook,
    perform: makeWebhookParser(),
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
      { key: 'data__effect', label: 'Causal Effect', type: 'number' },
      { key: 'data__p_value', label: 'P-Value', type: 'number' },
      { key: 'data__underpowered', label: 'Underpowered', type: 'boolean' },
    ],
  },
};
