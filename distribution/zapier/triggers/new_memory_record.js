const { integerValue, parseCsv, request } = require('../lib/client');

const perform = async (z, bundle) => {
  const body = {
    query: bundle.inputData.query || '',
    limit: integerValue(bundle.inputData.limit, 'limit', 20),
    tail: true,
  };
  const context = parseCsv(bundle.inputData.context);
  if (context.length > 0) {
    body.context = context;
  }
  const res = await request(z, bundle, {
    method: 'POST',
    path: '/v1/memory/record-search',
    body,
  });
  const results = Array.isArray(res.results) ? res.results : [];
  return results.map((rec) => ({
    id: `${rec.id}@v${rec.version || 1}`,
    record_id: rec.id,
    ...rec,
  }));
};

module.exports = {
  key: 'new_memory_record',
  noun: 'Memory Record',
  display: {
    label: 'New Memory Record',
    description: 'Triggers when new or updated versioned memory records match an optional query and scope.',
  },
  operation: {
    inputFields: [
      {
        key: 'query',
        label: 'Search Query',
        type: 'string',
        required: false,
        helpText: 'Optional full-text query to filter matching records.',
      },
      {
        key: 'context',
        label: 'Context Scope Labels',
        type: 'string',
        required: false,
        helpText: 'Comma-separated scope labels (e.g. agent:support,user:alice).',
      },
      {
        key: 'limit',
        label: 'Limit',
        type: 'integer',
        required: false,
        default: '20',
      },
    ],
    perform,
    sample: {
      id: 'rec-1@v1',
      record_id: 'rec-1',
      kind: 'fact',
      version: 1,
      payload: { text: 'Customer prefers concise replies.' },
      scope: { agent: 'support' },
    },
    outputFields: [
      { key: 'id', label: 'Unique Key' },
      { key: 'record_id', label: 'Record ID' },
      { key: 'kind', label: 'Kind' },
      { key: 'version', label: 'Version', type: 'integer' },
      { key: 'payload__text', label: 'Text' },
    ],
  },
};
