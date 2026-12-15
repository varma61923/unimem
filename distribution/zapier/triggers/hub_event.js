const { request } = require('../lib/client');
const { makeSubscribeHook, makeWebhookParser, unsubscribeHook } = require('../lib/hooks');

const ALL_EVENTS = {
  'trace.created': 'trace.created',
  'trace.quarantined': 'trace.quarantined',
  'trace.deleted': 'trace.deleted',
  'experiment.started': 'experiment.started',
  'experiment.stopped': 'experiment.stopped',
  'experiment.verdict': 'experiment.verdict',
  'retention.purged': 'retention.purged',
  'legal_hold.placed': 'legal_hold.placed',
  'legal_hold.released': 'legal_hold.released',
  'usage.limit_reached': 'usage.limit_reached',
  'alert.triggered': 'alert.triggered',
  'report.generated': 'report.generated',
  'user.privileged_role_granted': 'user.privileged_role_granted',
};

const performList = async (z, bundle) => {
  const catalog = await request(z, bundle, {
    method: 'GET',
    path: '/api/v1/webhooks/events',
  });
  const events = Array.isArray(catalog.events) ? catalog.events : [];
  if (events.length === 0) {
    return [{ id: 'sample-event', type: 'trace.created', data: {} }];
  }
  return events.slice(0, 5).map((ev) => ({
    id: `sample-${ev.name}`,
    event_id: `sample-${ev.name}`,
    type: ev.name,
    description: ev.description,
    data: {},
  }));
};

module.exports = {
  key: 'hub_event',
  noun: 'Hub Event',
  display: {
    label: 'New Hub Event',
    description: 'Triggers when any selected UniMem Hub event fires (alerts, quarantine, legal hold, usage limits, experiments, traces).',
  },
  operation: {
    type: 'hook',
    inputFields: [
      {
        key: 'events',
        label: 'Event Types',
        type: 'string',
        list: true,
        required: false,
        choices: ALL_EVENTS,
        helpText: 'Select one or more UniMem Hub events (leave blank for all events).',
      },
      {
        key: 'hydrateTrace',
        label: 'Hydrate Trace Details',
        type: 'boolean',
        default: 'true',
        required: false,
      },
    ],
    performSubscribe: makeSubscribeHook(),
    performUnsubscribe: unsubscribeHook,
    perform: makeWebhookParser({ hydrateByDefault: true }),
    performList,
    sample: {
      id: '44444444-4444-4444-4444-444444444444',
      event_id: '44444444-4444-4444-4444-444444444444',
      type: 'alert.triggered',
      created_at: '2026-12-15T00:00:00+00:00',
      data: {
        rule_id: 'rule-1',
        metric: 'traces_total',
        comparator: 'gt',
        threshold: 100,
        value: 101,
      },
    },
    outputFields: [
      { key: 'id', label: 'Event ID' },
      { key: 'type', label: 'Event Type' },
      { key: 'created_at', label: 'Created At' },
    ],
  },
};
