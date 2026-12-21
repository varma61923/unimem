const { encodePathSegment, integerValue, numberValue, parseCsv, parseJson, request } = require('../lib/client');

const searchTraces = {
  key: 'search_traces',
  noun: 'Trace',
  display: {
    label: 'Find Traces',
    description: 'Search UniMem Hub traces by full-text query, scope, and bitemporal validity.',
  },
  operation: {
    inputFields: [
      { key: 'q', label: 'Query', type: 'string', required: true },
      { key: 'limit', label: 'Limit', type: 'integer', required: false, default: '10' },
      { key: 'scope', label: 'Scope', type: 'string', required: false },
      { key: 'as_of', label: 'As Of (ISO 8601)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const body = {
        q: bundle.inputData.q,
        limit: integerValue(bundle.inputData.limit, 'limit', 10),
      };
      if (bundle.inputData.scope) body.scope = bundle.inputData.scope;
      if (bundle.inputData.as_of) body.as_of = bundle.inputData.as_of;
      const res = await request(z, bundle, {
        method: 'POST',
        path: '/api/v1/traces/search',
        body,
      });
      return Array.isArray(res.results) ? res.results : [];
    },
    sample: {
      id: '11111111-1111-1111-1111-111111111111',
      title: 'Fix webhook retries',
      context_text: 'Retries duplicated events',
      solution_text: 'Use idempotency_key',
      tags: ['webhooks'],
      trust: 0.9,
    },
  },
};

const getTrace = {
  key: 'get_trace',
  noun: 'Trace',
  display: {
    label: 'Get Trace by ID',
    description: 'Fetch a single UniMem trace by UUID.',
  },
  operation: {
    inputFields: [{ key: 'trace_id', label: 'Trace ID', type: 'string', required: true }],
    perform: async (z, bundle) => {
      try {
        const res = await request(z, bundle, {
          method: 'GET',
          path: `/api/v1/traces/${encodePathSegment(bundle.inputData.trace_id, 'trace_id')}`,
        });
        return res && res.id ? [res] : [];
      } catch (err) {
        if (err && err.status === 404) return [];
        throw err;
      }
    },
    sample: {
      id: '11111111-1111-1111-1111-111111111111',
      title: 'Fix webhook retries',
      context_text: 'Retries duplicated events',
      solution_text: 'Use idempotency_key',
    },
  },
};

const searchMemoryRecords = {
  key: 'search_memory_records',
  noun: 'Memory Record',
  display: {
    label: 'Find Memory Records',
    description: 'Search versioned MemoryRecords by query and context scope.',
  },
  operation: {
    inputFields: [
      { key: 'query', label: 'Query', type: 'string', required: false },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
      { key: 'limit', label: 'Limit', type: 'integer', required: false, default: '20' },
    ],
    perform: async (z, bundle) => {
      const body = {
        query: bundle.inputData.query || '',
        limit: integerValue(bundle.inputData.limit, 'limit', 20),
      };
      const context = parseCsv(bundle.inputData.context);
      if (context.length) body.context = context;
      const res = await request(z, bundle, {
        method: 'POST',
        path: '/v1/memory/record-search',
        body,
      });
      return Array.isArray(res.results) ? res.results : [];
    },
    sample: {
      id: 'rec-1',
      kind: 'fact',
      version: 1,
      payload: { text: 'Customer prefers concise replies.' },
    },
  },
};

const getProfile = {
  key: 'get_profile',
  noun: 'Profile',
  display: {
    label: 'Get Memory Profile',
    description: 'Retrieve dynamic and static scoped memory profile entries.',
  },
  operation: {
    inputFields: [
      { key: 'query', label: 'Query Filter', type: 'string', required: false },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
      { key: 'limit', label: 'Limit', type: 'integer', required: false, default: '10' },
    ],
    perform: async (z, bundle) => {
      const body = { limit: integerValue(bundle.inputData.limit, 'limit', 10) };
      if (bundle.inputData.query) body.query = bundle.inputData.query;
      const context = parseCsv(bundle.inputData.context);
      if (context.length) body.context = context;
      const res = await request(z, bundle, {
        method: 'POST',
        path: '/v1/memory/profile',
        body,
      });
      return [{ id: 'profile', ...res }];
    },
    sample: {
      id: 'profile',
      static: [],
      dynamic: [{ id: 'p1', text: 'Prefers concise answers.' }],
    },
  },
};

const recallMemory = {
  key: 'recall_memory',
  noun: 'Memory Recall',
  display: {
    label: 'Recall Memory (Gateway)',
    description: 'Reflect and recall governed evidence with an occasion ID on a Local Gateway.',
  },
  operation: {
    inputFields: [
      { key: 'query', label: 'Query', type: 'string', required: true },
      { key: 'budget', label: 'Token Budget', type: 'integer', required: false, default: '600' },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const body = {
        query: bundle.inputData.query,
        budget: integerValue(bundle.inputData.budget, 'budget', 600),
      };
      const context = parseCsv(bundle.inputData.context);
      if (context.length) body.context = context;
      const res = await request(z, bundle, {
        method: 'POST',
        path: '/v1/memory/reflect',
        body,
      });
      return [{ id: res.occasion_id || 'recall', ...res }];
    },
    sample: {
      id: 'occ-1',
      occasion_id: 'occ-1',
      context: 'Recalled memory context',
      evidence: [],
    },
  },
};

const searchMarketplace = {
  key: 'search_marketplace',
  noun: 'Marketplace Listing',
  display: {
    label: 'Find Marketplace Listings',
    description: 'Browse verified lesson listings in the UniMem Marketplace.',
  },
  operation: {
    inputFields: [
      { key: 'q', label: 'Query', type: 'string', required: false },
      { key: 'limit', label: 'Limit', type: 'integer', required: false, default: '20' },
    ],
    perform: async (z, bundle) => {
      const params = { limit: integerValue(bundle.inputData.limit, 'limit', 20) };
      if (bundle.inputData.q) params.q = bundle.inputData.q;
      const res = await request(z, bundle, {
        method: 'GET',
        path: '/api/v1/market/listings',
        params,
      });
      return Array.isArray(res.listings) ? res.listings : [];
    },
    sample: {
      id: 'listing-1',
      name: 'Retry-safe webhook handling',
      lift: 0.25,
      status: 'listed',
    },
  },
};

const searchCommons = {
  key: 'search_commons',
  noun: 'Commons Candidate',
  display: {
    label: 'Search Commons Knowledge Base',
    description: 'Query the curated Knowledge Base with a locally signed MinHash signature.',
  },
  operation: {
    inputFields: [
      { key: 'query_signature', label: 'MinHash Signature (JSON Array)', type: 'text', required: true },
      { key: 'limit', label: 'Limit', type: 'integer', required: false, default: '10' },
      { key: 'agent_type', label: 'Agent Type', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const signature = parseJson(bundle.inputData.query_signature, 'query_signature');
      if (signature !== undefined && !Array.isArray(signature)) {
        throw new Error('query_signature must be a JSON array');
      }
      const body = {
        query_signature: signature || [],
        limit: integerValue(bundle.inputData.limit, 'limit', 10),
      };
      if (bundle.inputData.agent_type) body.agent_type = bundle.inputData.agent_type;
      const res = await request(z, bundle, {
        method: 'POST',
        path: '/api/v1/commons/search',
        body,
      });
      return [{ id: 'commons-search', ...res }];
    },
    sample: {
      id: 'commons-search',
      candidates: [],
    },
  },
};

const getLearningStatus = {
  key: 'get_learning_status',
  noun: 'Learning Status',
  display: {
    label: 'Get Learning Status',
    description: 'Read current measured-learning experiment status and active delivery policy.',
  },
  operation: {
    inputFields: [
      { key: 'experiment_id', label: 'Experiment ID', type: 'string', required: false },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const params = {};
      if (bundle.inputData.experiment_id) params.experiment_id = bundle.inputData.experiment_id;
      const context = parseCsv(bundle.inputData.context);
      if (context.length) params.context = context;
      const res = await request(z, bundle, {
        method: 'GET',
        path: '/v1/learning/status',
        params,
      });
      return [{ id: res.experiment_id || 'learning-status', ...res }];
    },
    sample: {
      id: 'exp-1',
      mode: 'adaptive',
    },
  },
};

const getFleetOutcomes = {
  key: 'get_fleet_outcomes',
  noun: 'Fleet Outcomes',
  display: {
    label: 'Get Fleet Outcomes',
    description: 'Read observed fleet outcomes and causal integrity report.',
  },
  operation: {
    inputFields: [{ key: 'agent_type', label: 'Agent Type', type: 'string', required: false }],
    perform: async (z, bundle) => {
      const params = {};
      if (bundle.inputData.agent_type) params.agent_type = bundle.inputData.agent_type;
      const res = await request(z, bundle, {
        method: 'GET',
        path: '/api/v1/outcomes/fleet',
        params,
      });
      return [{ id: 'fleet-outcomes', ...res }];
    },
    sample: {
      id: 'fleet-outcomes',
      causal: { integrity: { effects_readable: true } },
    },
  },
};

const getAccountUsage = {
  key: 'get_account_usage',
  noun: 'Account Usage',
  display: {
    label: 'Get Account Usage',
    description: 'Check current plan entitlements, trace usage, and active agent counts.',
  },
  operation: {
    inputFields: [
      {
        key: 'period',
        label: 'Billing Period (Optional)',
        type: 'string',
        required: false,
        helpText: 'Optional label for Zap step organization; Hub returns the active billing period.',
      },
    ],
    perform: async (z, bundle) => {
      const res = await request(z, bundle, {
        method: 'GET',
        path: '/api/v1/usage',
      });
      return [{ id: res.period || 'usage', ...res }];
    },
    sample: {
      id: '2026-12',
      plan: 'community',
      traces: { used: 10, limit: 10000 },
    },
  },
};

const getWorkingSet = {
  key: 'get_working_set',
  noun: 'Working Set',
  display: {
    label: 'Get Proven Working Set',
    description: 'Fetch proven high-lift memories formatted for system prompt pinning.',
  },
  operation: {
    inputFields: [
      { key: 'budget_chars', label: 'Character Budget', type: 'integer', required: false, default: '4000' },
    ],
    perform: async (z, bundle) => {
      const params = {};
      const budgetChars = integerValue(bundle.inputData.budget_chars, 'budget_chars');
      if (budgetChars !== undefined) params.budget_chars = budgetChars;
      const res = await request(z, bundle, {
        method: 'GET',
        path: '/api/v1/working-set',
        params,
      });
      return [{ id: 'working-set', ...res }];
    },
    sample: {
      id: 'working-set',
      established: false,
      block: '',
    },
  },
};

const getValueDelivered = {
  key: 'get_value_delivered',
  noun: 'Value Delivered',
  display: {
    label: 'Get Value Delivered',
    description: 'Read causal value delivered and cryptographic value ledger.',
  },
  operation: {
    inputFields: [
      { key: 'value_per_occasion', label: 'Value Per Occasion ($)', type: 'number', required: false },
    ],
    perform: async (z, bundle) => {
      const params = {};
      const valuePerOccasion = numberValue(bundle.inputData.value_per_occasion, 'value_per_occasion');
      if (valuePerOccasion !== undefined) {
        params.value_per_occasion = valuePerOccasion;
      }
      const res = await request(z, bundle, {
        method: 'GET',
        path: '/api/v1/value',
        params,
      });
      return [{ id: 'value-delivered', ...res }];
    },
    sample: {
      id: 'value-delivered',
      occasions_improved: 0,
    },
  },
};

const findSubjectTraces = {
  key: 'find_subject_traces',
  noun: 'Subject Traces',
  display: {
    label: 'Find Traces by Subject',
    description: 'Locate all traces tagged with a data-subject ID (GDPR/HIPAA).',
  },
  operation: {
    inputFields: [{ key: 'subject_id', label: 'Subject ID', type: 'string', required: true }],
    perform: async (z, bundle) => {
      const res = await request(z, bundle, {
        method: 'GET',
        path: `/api/v1/subjects/${encodeURIComponent(bundle.inputData.subject_id)}/traces`,
      });
      return Array.isArray(res.results) ? res.results : [];
    },
    sample: {
      id: '11111111-1111-1111-1111-111111111111',
      title: 'Subject Trace',
      subject_ids: ['cust-123'],
    },
  },
};

const conversationRecall = {
  key: 'conversation_recall',
  noun: 'Conversation Recall',
  display: {
    label: 'Recall Conversation (Gateway)',
    description: 'Recall dated conversation turns relevant to a query on a Local Gateway.',
  },
  operation: {
    inputFields: [
      { key: 'query', label: 'Query', type: 'string', required: true },
      { key: 'space', label: 'Space', type: 'string', required: false },
      { key: 'budget', label: 'Token Budget', type: 'integer', required: false, default: '600' },
    ],
    perform: async (z, bundle) => {
      const body = {
        space: bundle.inputData.space || 'default',
        question: bundle.inputData.query,
        budget: integerValue(bundle.inputData.budget, 'budget', 600),
      };
      const res = await request(z, bundle, {
        method: 'POST',
        path: '/v1/conversation/recall',
        body,
      });
      return [{ id: bundle.inputData.space || 'conversation', ...res }];
    },
    sample: {
      id: 'default',
      context: 'Dated conversation turns',
      turns: [],
    },
  },
};

const searchFacts = {
  key: 'search_facts',
  noun: 'Memory Fact',
  display: {
    label: 'Search Memory Facts (Gateway)',
    description: 'Search scoped facts and entities on a UniMem Local Gateway.',
  },
  operation: {
    inputFields: [
      { key: 'query', label: 'Query', type: 'string', required: true },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const body = { query: bundle.inputData.query };
      const context = parseCsv(bundle.inputData.context);
      if (context.length) body.context = context;
      const res = await request(z, bundle, {
        method: 'POST',
        path: '/v1/memory/search',
        body,
      });
      return [{ id: 'memory-search', ...res }];
    },
    sample: {
      id: 'memory-search',
      facts: [],
    },
  },
};

const gatewayRecall = {
  key: 'gateway_recall',
  noun: 'Gateway Recall',
  display: {
    label: 'Gateway Recall (Community & Enterprise)',
    description: 'Recall eligible memories with holdout measurement on a UniMem Local Gateway.',
  },
  operation: {
    inputFields: [
      { key: 'query', label: 'Query', type: 'string', required: true },
      {
        key: 'top_k',
        label: 'Top K',
        type: 'integer',
        required: false,
        default: '5',
        helpText: 'Maximum store memory candidates to rank before causal assignment.',
      },
      { key: 'occasion_id', label: 'Occasion ID', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const body = {
        occasion_id: bundle.inputData.occasion_id || `zap-${Date.now()}`,
        query: bundle.inputData.query,
        top_k: integerValue(bundle.inputData.top_k, 'top_k', 5),
      };
      const res = await request(z, bundle, {
        method: 'POST',
        path: '/v1/recall',
        body,
      });
      return [{ id: body.occasion_id, ...res }];
    },
    sample: {
      id: 'zap-occ-1',
      context: 'Recalled memories',
    },
  },
};

module.exports = {
  [searchTraces.key]: searchTraces,
  [getTrace.key]: getTrace,
  [searchMemoryRecords.key]: searchMemoryRecords,
  [getProfile.key]: getProfile,
  [recallMemory.key]: recallMemory,
  [searchFacts.key]: searchFacts,
  [gatewayRecall.key]: gatewayRecall,
  [searchMarketplace.key]: searchMarketplace,
  [searchCommons.key]: searchCommons,
  [getLearningStatus.key]: getLearningStatus,
  [getFleetOutcomes.key]: getFleetOutcomes,
  [getAccountUsage.key]: getAccountUsage,
  [getWorkingSet.key]: getWorkingSet,
  [getValueDelivered.key]: getValueDelivered,
  [findSubjectTraces.key]: findSubjectTraces,
  [conversationRecall.key]: conversationRecall,
};
