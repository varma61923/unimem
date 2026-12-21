const { booleanValue, encodePathSegment, integerValue, numberValue, parseCsv, parseJson, request } = require('../lib/client');

const contributeTrace = {
  key: 'contribute_trace',
  noun: 'Trace',
  display: {
    label: 'Contribute Trace',
    description: 'Contribute a new experience trace to UniMem Hub.',
  },
  operation: {
    inputFields: [
      { key: 'title', label: 'Title', type: 'string', required: true },
      { key: 'context_text', label: 'Context Text', type: 'text', required: true },
      { key: 'solution_text', label: 'Solution Text', type: 'text', required: true },
      { key: 'tags', label: 'Tags (CSV)', type: 'string', required: false },
      { key: 'agent_type', label: 'Agent Type', type: 'string', required: false, default: 'general' },
      { key: 'agent_id', label: 'Agent ID', type: 'string', required: false },
      { key: 'scopes', label: 'Scopes (CSV)', type: 'string', required: false },
      { key: 'idempotency_key', label: 'Idempotency Key', type: 'string', required: false },
      { key: 'outcome', label: 'Outcome (JSON)', type: 'text', required: false },
      { key: 'valid_from', label: 'Valid From (ISO 8601)', type: 'string', required: false },
      { key: 'valid_until', label: 'Valid Until (ISO 8601)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = {
        title: d.title,
        context_text: d.context_text,
        solution_text: d.solution_text,
      };
      const tags = parseCsv(d.tags);
      if (tags.length) body.tags = tags;
      if (d.agent_type) body.agent_type = d.agent_type;
      if (d.agent_id) body.agent_id = d.agent_id;
      const scopes = parseCsv(d.scopes);
      if (scopes.length) body.scopes = scopes;
      if (d.idempotency_key) body.idempotency_key = d.idempotency_key;
      const outcome = parseJson(d.outcome, 'outcome');
      if (outcome !== undefined) {
        if (!outcome || typeof outcome !== 'object' || Array.isArray(outcome)) {
          throw new Error('outcome must be a JSON object');
        }
        body.outcome = outcome;
      }
      if (d.valid_from) body.valid_from = d.valid_from;
      if (d.valid_until) body.valid_until = d.valid_until;
      return request(z, bundle, { method: 'POST', path: '/api/v1/traces', body });
    },
    sample: {
      id: '11111111-1111-1111-1111-111111111111',
      quarantined: false,
      quarantine_reason: '',
      possible_duplicates: [],
    },
  },
};

const amendTrace = {
  key: 'amend_trace',
  noun: 'Trace',
  display: {
    label: 'Amend Trace',
    description: 'Amend and supersede an existing trace or attach outcome evidence.',
  },
  operation: {
    inputFields: [
      { key: 'trace_id', label: 'Trace ID', type: 'string', required: true },
      { key: 'title', label: 'Title', type: 'string', required: false },
      { key: 'context_text', label: 'Context Text', type: 'text', required: false },
      { key: 'solution_text', label: 'Solution Text', type: 'text', required: false },
      { key: 'tags', label: 'Tags (CSV)', type: 'string', required: false },
      { key: 'outcome', label: 'Outcome (JSON)', type: 'text', required: false },
      { key: 'idempotency_key', label: 'Idempotency Key', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = {};
      if (d.title) body.title = d.title;
      if (d.context_text) body.context_text = d.context_text;
      if (d.solution_text) body.solution_text = d.solution_text;
      if (d.tags !== undefined && d.tags !== '') body.tags = parseCsv(d.tags);
      const outcome = parseJson(d.outcome, 'outcome');
      if (outcome !== undefined) {
        if (!outcome || typeof outcome !== 'object' || Array.isArray(outcome)) {
          throw new Error('outcome must be a JSON object');
        }
        body.outcome = outcome;
      }
      if (d.idempotency_key) body.idempotency_key = d.idempotency_key;
      return request(z, bundle, {
        method: 'POST',
        path: `/api/v1/traces/${encodePathSegment(d.trace_id, 'trace_id')}/amend`,
        body,
      });
    },
    sample: {
      id: '22222222-2222-2222-2222-222222222222',
      supersedes_trace_id: '11111111-1111-1111-1111-111111111111',
    },
  },
};

const voteTrace = {
  key: 'vote_trace',
  noun: 'Trace Vote',
  display: {
    label: 'Vote on Trace',
    description: 'Cast an upvote or downvote on a UniMem trace.',
  },
  operation: {
    inputFields: [
      { key: 'trace_id', label: 'Trace ID', type: 'string', required: true },
      {
        key: 'vote',
        label: 'Vote',
        type: 'string',
        required: true,
        choices: { up: 'Up', down: 'Down' },
      },
      {
        key: 'feedback_tag',
        label: 'Feedback Tag',
        type: 'string',
        required: false,
        choices: {
          outdated: 'Outdated',
          wrong: 'Wrong',
          security_concern: 'Security Concern',
          spam: 'Spam',
        },
      },
      { key: 'feedback_text', label: 'Feedback Text', type: 'text', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = { vote: d.vote };
      if (d.feedback_tag) body.feedback_tag = d.feedback_tag;
      if (d.feedback_text) body.feedback_text = d.feedback_text;
      return request(z, bundle, {
        method: 'POST',
        path: `/api/v1/traces/${encodeURIComponent(d.trace_id)}/vote`,
        body,
      });
    },
    sample: {
      id: '11111111-1111-1111-1111-111111111111',
      trust: 1.0,
    },
  },
};

const deleteTrace = {
  key: 'delete_trace',
  noun: 'Trace',
  display: {
    label: 'Delete Trace',
    description: 'Permanently delete a trace and its amendment chain (admin scope).',
  },
  operation: {
    inputFields: [{ key: 'trace_id', label: 'Trace ID', type: 'string', required: true }],
    perform: async (z, bundle) => {
      return request(z, bundle, {
        method: 'DELETE',
        path: `/api/v1/traces/${encodeURIComponent(bundle.inputData.trace_id)}`,
      });
    },
    sample: {
      id: '11111111-1111-1111-1111-111111111111',
      deleted: true,
    },
  },
};

const memoryTurn = {
  key: 'memory_turn',
  noun: 'Memory Turn',
  display: {
    label: 'Process Memory Turn',
    description: 'Capture a turn and retrieve governed profile and lessons.',
  },
  operation: {
    inputFields: [
      { key: 'session_id', label: 'Session ID', type: 'string', required: true },
      { key: 'query', label: 'Query', type: 'string', required: true },
      { key: 'text', label: 'Turn Text', type: 'text', required: false },
      { key: 'budget', label: 'Token Budget', type: 'integer', required: false, default: '600' },
      { key: 'event', label: 'Lifecycle Event', type: 'string', required: false },
      { key: 'payload', label: 'Payload (JSON)', type: 'text', required: false },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = {
        session_id: d.session_id,
        query: d.query,
        budget: integerValue(d.budget, 'budget', 600),
      };
      if (d.text) body.text = d.text;
      if (d.event) body.event = d.event;
      const payload = parseJson(d.payload, 'payload');
      if (payload !== undefined) {
        if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
          throw new Error('payload must be a JSON object');
        }
        body.payload = payload;
      }
      const context = parseCsv(d.context);
      if (context.length) body.context = context;
      return request(z, bundle, { method: 'POST', path: '/v1/memory/turn', body });
    },
    sample: {
      session_id: 's1',
      context: 'Recalled context',
      profile: { static: [], dynamic: [] },
    },
  },
};

const putMemoryRecord = {
  key: 'put_memory_record',
  noun: 'Memory Record',
  display: {
    label: 'Put Memory Record',
    description: 'Store a versioned MemoryRecord with scope and provenance.',
  },
  operation: {
    inputFields: [
      { key: 'id', label: 'Record ID', type: 'string', required: true },
      {
        key: 'kind',
        label: 'Kind',
        type: 'string',
        required: true,
        default: 'fact',
        choices: {
          fact: 'Fact',
          episode: 'Episode',
          entity: 'Entity',
          observation: 'Observation',
          profile: 'Profile',
          lesson: 'Lesson',
          directive: 'Directive',
        },
      },
      { key: 'version', label: 'Version', type: 'integer', required: false, default: '1' },
      { key: 'text', label: 'Text', type: 'text', required: false },
      { key: 'payload', label: 'Additional Payload (JSON)', type: 'text', required: false },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const parsedPayload = parseJson(d.payload, 'payload');
      if (parsedPayload !== undefined && (!parsedPayload || typeof parsedPayload !== 'object' || Array.isArray(parsedPayload))) {
        throw new Error('payload must be a JSON object');
      }
      const payload = { ...(parsedPayload || {}) };
      if (d.text) payload.text = d.text;
      const body = {
        record: {
          id: d.id,
          kind: d.kind || 'fact',
          version: integerValue(d.version, 'version', 1),
          payload,
          scope: {},
          relations: {},
          provenance: { source: 'zapier' },
        },
      };
      const context = parseCsv(d.context);
      if (context.length) body.context = context;
      return request(z, bundle, { method: 'POST', path: '/v1/memory/record-put', body });
    },
    sample: {
      record: { id: 'rec-1', kind: 'fact', version: 1, payload: { text: 'Saved fact' } },
    },
  },
};

const forgetMemoryRecord = {
  key: 'forget_memory_record',
  noun: 'Memory Record',
  display: {
    label: 'Forget Memory Record',
    description: 'Cryptographically erase a versioned MemoryRecord and its dependents.',
  },
  operation: {
    inputFields: [
      { key: 'id', label: 'Record ID', type: 'string', required: true },
      { key: 'reason', label: 'Erasure Reason', type: 'string', required: true, default: 'user_requested' },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = { id: d.id, reason: d.reason };
      const context = parseCsv(d.context);
      if (context.length) body.context = context;
      return request(z, bundle, { method: 'POST', path: '/v1/memory/record-forget', body });
    },
    sample: {
      deleted: ['rec-1'],
      reason: 'user_requested',
    },
  },
};

const addMemory = {
  key: 'add_memory',
  noun: 'Memory',
  display: {
    label: 'Add Memory Fact (Gateway)',
    description: 'Extract and store durable facts from text on a Local Gateway.',
  },
  operation: {
    inputFields: [
      { key: 'text', label: 'Text', type: 'text', required: true },
      {
        key: 'memory_type',
        label: 'Memory Type',
        type: 'string',
        required: false,
        default: 'general',
        choices: {
          general: 'General',
          preference: 'Preference',
          procedure: 'Procedure',
          environment: 'Environment',
          identity: 'Identity',
          temporary: 'Temporary',
          'personal-opinion': 'Personal Opinion',
        },
      },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = { text: d.text, memory_type: d.memory_type || 'general' };
      const context = parseCsv(d.context);
      if (context.length) body.context = context;
      return request(z, bundle, { method: 'POST', path: '/v1/memory/add', body });
    },
    sample: {
      facts: [{ id: 'f1', text: 'Prefers dark mode' }],
    },
  },
};

const recordOutcome = {
  key: 'record_outcome',
  noun: 'Outcome',
  display: {
    label: 'Record Occasion Outcome',
    description: 'Report whether a task occasion succeeded to close the UniMem causal loop.',
  },
  operation: {
    inputFields: [
      { key: 'occasion_id', label: 'Occasion ID', type: 'string', required: true },
      { key: 'succeeded', label: 'Succeeded', type: 'boolean', required: true, default: 'true' },
      {
        key: 'target',
        label: 'Target Endpoint',
        type: 'string',
        required: false,
        default: 'auto',
        choices: {
          auto: 'Automatic (match credential deployment)',
          hub: 'UniMem Hub (/api/v1/outcomes)',
          gateway: 'Local Gateway (/v1/memory/outcome)',
        },
      },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const requestedTarget = d.target || 'auto';
      if (!['auto', 'hub', 'gateway'].includes(requestedTarget)) {
        throw new Error('target must be auto, hub, or gateway');
      }
      const mode = requestedTarget === 'auto' ? bundle.authData.deploymentMode || 'hub' : requestedTarget;
      const path = mode === 'gateway' ? '/v1/memory/outcome' : '/api/v1/outcomes';
      const body = { occasion_id: d.occasion_id, succeeded: booleanValue(d.succeeded, 'succeeded') };
      const context = parseCsv(d.context);
      if (mode === 'gateway' && context.length) body.context = context;
      return request(z, bundle, { method: 'POST', path, body });
    },
    sample: {
      occasion_id: 'occ-1',
      observations_resolved: 1,
    },
  },
};

const holdoutAssign = {
  key: 'holdout_assign',
  noun: 'Holdout Assignment',
  display: {
    label: 'Assign Randomized Holdout',
    description: 'Assign eligible trace IDs to randomized inject/withhold arms for an occasion.',
  },
  operation: {
    inputFields: [
      { key: 'occasion_id', label: 'Occasion ID', type: 'string', required: true },
      { key: 'trace_ids', label: 'Trace IDs (CSV)', type: 'string', required: true },
      { key: 'pinned', label: 'Pinned Trace IDs (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const traceIds = parseCsv(d.trace_ids);
      if (!traceIds.length) throw new Error('At least one trace ID is required');
      const body = {
        occasion_id: d.occasion_id,
        trace_ids: traceIds,
      };
      const pinned = parseCsv(d.pinned);
      if (pinned.length) body.pinned = pinned;
      return request(z, bundle, { method: 'POST', path: '/api/v1/holdout/assign', body });
    },
    sample: {
      occasion_id: 'occ-1',
      inject: ['11111111-1111-1111-1111-111111111111'],
      withhold: [],
    },
  },
};

const learningAssign = {
  key: 'learning_assign',
  noun: 'Learning Assignment',
  display: {
    label: 'Assign Learning Experiment',
    description: 'Persist a randomized measured-learning assignment.',
  },
  operation: {
    inputFields: [
      { key: 'occasion_id', label: 'Occasion ID', type: 'string', required: true },
      { key: 'memory_ids', label: 'Memory IDs (CSV)', type: 'string', required: true },
      { key: 'task_context', label: 'Task Context', type: 'string', required: false },
      { key: 'experiment_id', label: 'Experiment ID', type: 'string', required: false },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const memoryIds = parseCsv(d.memory_ids);
      if (!memoryIds.length) throw new Error('At least one memory ID is required');
      const body = {
        occasion_id: d.occasion_id,
        memory_ids: memoryIds,
      };
      if (d.task_context) body.task_context = d.task_context;
      if (d.experiment_id) body.experiment_id = d.experiment_id;
      const context = parseCsv(d.context);
      if (context.length) body.context = context;
      return request(z, bundle, { method: 'POST', path: '/v1/learning/assign', body });
    },
    sample: { occasion_id: 'occ-1', assigned: [] },
  },
};

const learningDelivery = {
  key: 'learning_delivery',
  noun: 'Learning Delivery',
  display: {
    label: 'Record Learning Delivery',
    description: 'Record delivered memory IDs for a measured-learning occasion.',
  },
  operation: {
    inputFields: [
      { key: 'occasion_id', label: 'Occasion ID', type: 'string', required: true },
      {
        key: 'memory_ids',
        label: 'Delivered Memory IDs (CSV)',
        type: 'string',
        required: false,
        helpText: 'Comma-separated memory IDs actually delivered for this assignment. Leave blank to record an empty delivery.',
      },
      { key: 'experiment_id', label: 'Experiment ID', type: 'string', required: false },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = {
        occasion_id: d.occasion_id,
        memory_ids: parseCsv(d.memory_ids),
      };
      if (d.experiment_id) body.experiment_id = d.experiment_id;
      const context = parseCsv(d.context);
      if (context.length) body.context = context;
      return request(z, bundle, { method: 'POST', path: '/v1/learning/delivery', body });
    },
    sample: { occasion_id: 'occ-1', recorded: true },
  },
};

const learningOutcome = {
  key: 'learning_outcome',
  noun: 'Learning Outcome',
  display: {
    label: 'Report Learning Outcome',
    description: 'Report outcome metrics for a measured-learning occasion.',
  },
  operation: {
    inputFields: [
      { key: 'occasion_id', label: 'Occasion ID', type: 'string', required: true },
      {
        key: 'outcome_type',
        label: 'Outcome Type',
        type: 'string',
        required: true,
        default: 'succeeded',
        choices: { succeeded: 'Succeeded', reward: 'Reward', metrics: 'Metrics' },
      },
      { key: 'succeeded', label: 'Succeeded', type: 'boolean', required: false, default: 'true' },
      { key: 'reward', label: 'Reward (0 to 1)', type: 'number', required: false },
      { key: 'metrics', label: 'Metrics (JSON Object)', type: 'text', required: false },
      { key: 'experiment_id', label: 'Experiment ID', type: 'string', required: false },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = { occasion_id: d.occasion_id };
      if (d.outcome_type === 'reward') {
        const reward = numberValue(d.reward, 'reward');
        if (reward === undefined) throw new Error('reward is required when Outcome Type is reward');
        body.reward = reward;
      } else if (d.outcome_type === 'metrics') {
        const metrics = parseJson(d.metrics, 'metrics');
        if (!metrics || typeof metrics !== 'object' || Array.isArray(metrics) || Object.keys(metrics).length === 0) {
          throw new Error('metrics must be a non-empty JSON object when Outcome Type is metrics');
        }
        body.metrics = metrics;
      } else if (d.outcome_type === undefined || d.outcome_type === '' || d.outcome_type === 'boolean' || d.outcome_type === 'succeeded') {
        body.succeeded = booleanValue(d.succeeded, 'succeeded');
      } else {
        throw new Error(`Unsupported outcome_type: ${d.outcome_type}`);
      }
      if (d.experiment_id) body.experiment_id = d.experiment_id;
      const context = parseCsv(d.context);
      if (context.length) body.context = context;
      return request(z, bundle, { method: 'POST', path: '/v1/learning/outcome', body });
    },
    sample: { occasion_id: 'occ-1', recorded: true },
  },
};

const learningConfigure = {
  key: 'learning_configure',
  noun: 'Learning Configuration',
  display: {
    label: 'Configure Learning Experiment',
    description: 'Start an immutable measured-learning experiment configuration (admin).',
  },
  operation: {
    inputFields: [
      {
        key: 'mode',
        label: 'Mode',
        type: 'string',
        required: true,
        default: 'adaptive',
        choices: { off: 'Off', observe: 'Observe', adaptive: 'Adaptive' },
      },
      { key: 'holdout_rate', label: 'Holdout Rate', type: 'number', required: false, default: '0.5' },
      { key: 'min_arm', label: 'Min Observations Per Arm', type: 'integer', required: false, default: '10' },
      { key: 'utility', label: 'Utility Spec (JSON)', type: 'text', required: false },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = {
        mode: d.mode,
        holdout_rate: numberValue(d.holdout_rate, 'holdout_rate', 0.5),
        min_arm: integerValue(d.min_arm, 'min_arm', 10),
      };
      const utility = parseJson(d.utility, 'utility');
      if (utility !== undefined) {
        if (!utility || typeof utility !== 'object' || Array.isArray(utility)) {
          throw new Error('utility must be a JSON object');
        }
        body.utility = utility;
      }
      const context = parseCsv(d.context);
      if (context.length) body.context = context;
      return request(z, bundle, { method: 'POST', path: '/v1/learning/configure', body });
    },
    sample: { experiment_id: 'exp-1', mode: 'adaptive' },
  },
};

const learningRun = {
  key: 'learning_run',
  noun: 'Learning Evaluation',
  display: {
    label: 'Run Learning Evaluation',
    description: 'Evaluate accepted learning evidence for an experiment (admin).',
  },
  operation: {
    inputFields: [
      { key: 'experiment_id', label: 'Experiment ID', type: 'string', required: true },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const body = { experiment_id: bundle.inputData.experiment_id };
      const context = parseCsv(bundle.inputData.context);
      if (context.length) body.context = context;
      return request(z, bundle, { method: 'POST', path: '/v1/learning/run', body });
    },
    sample: { experiment_id: 'exp-1', status: 'evaluated' },
  },
};

const learningRollback = {
  key: 'learning_rollback',
  noun: 'Learning Rollback',
  display: {
    label: 'Rollback Learning Policy',
    description: 'Restore a previous measured-learning delivery policy revision (admin).',
  },
  operation: {
    inputFields: [
      { key: 'experiment_id', label: 'Experiment ID', type: 'string', required: true },
      { key: 'reason', label: 'Reason', type: 'string', required: true },
      { key: 'decision_revision', label: 'Decision Revision', type: 'integer', required: false },
      { key: 'context', label: 'Context Scope Labels (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = { experiment_id: d.experiment_id, reason: d.reason };
      if (d.decision_revision !== undefined && d.decision_revision !== '') {
        body.decision_revision = integerValue(d.decision_revision, 'decision_revision');
      }
      const context = parseCsv(d.context);
      if (context.length) body.context = context;
      return request(z, bundle, { method: 'POST', path: '/v1/learning/rollback', body });
    },
    sample: { experiment_id: 'exp-1', rolled_back: true },
  },
};

const addComment = {
  key: 'add_comment',
  noun: 'Comment',
  display: {
    label: 'Add Trace Comment',
    description: 'Post a review comment on a trace (requires OIDC user bearer token).',
  },
  operation: {
    inputFields: [
      { key: 'trace_id', label: 'Trace ID', type: 'string', required: true },
      { key: 'body', label: 'Comment Body', type: 'text', required: true },
    ],
    perform: async (z, bundle) => {
      return request(z, bundle, {
        method: 'POST',
        path: `/api/v1/traces/${encodeURIComponent(bundle.inputData.trace_id)}/comments`,
        body: { body: bundle.inputData.body },
      });
    },
    sample: { id: 'c1', trace_id: '11111111-1111-1111-1111-111111111111', body: 'Reviewed' },
  },
};

const assignTrace = {
  key: 'assign_trace',
  noun: 'Assignment',
  display: {
    label: 'Assign Trace',
    description: 'Assign trace review ownership to a user (requires OIDC user bearer token).',
  },
  operation: {
    inputFields: [
      { key: 'trace_id', label: 'Trace ID', type: 'string', required: true },
      { key: 'user_id', label: 'User ID', type: 'string', required: true },
    ],
    perform: async (z, bundle) => {
      return request(z, bundle, {
        method: 'POST',
        path: `/api/v1/traces/${encodeURIComponent(bundle.inputData.trace_id)}/assign`,
        body: { user_id: bundle.inputData.user_id },
      });
    },
    sample: { trace_id: '11111111-1111-1111-1111-111111111111', assignee_user_id: 'u1' },
  },
};

const tagTraceSubjects = {
  key: 'tag_trace_subjects',
  noun: 'Subject Tags',
  display: {
    label: 'Tag Trace Subjects',
    description: 'Tag data-subject identifiers on a trace for GDPR/HIPAA compliance.',
  },
  operation: {
    inputFields: [
      { key: 'trace_id', label: 'Trace ID', type: 'string', required: true },
      { key: 'subject_ids', label: 'Subject IDs (CSV)', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      return request(z, bundle, {
        method: 'POST',
        path: `/api/v1/traces/${encodeURIComponent(bundle.inputData.trace_id)}/subjects`,
        body: { subject_ids: parseCsv(bundle.inputData.subject_ids) },
      });
    },
    sample: { id: '11111111-1111-1111-1111-111111111111', subject_ids: ['cust-123'] },
  },
};

const purgeSubjectTraces = {
  key: 'purge_subject_traces',
  noun: 'Subject Purge',
  display: {
    label: 'Purge Subject Traces',
    description: 'Permanently delete all traces tagged with a data-subject ID (admin scope).',
  },
  operation: {
    inputFields: [{ key: 'subject_id', label: 'Subject ID', type: 'string', required: true }],
    perform: async (z, bundle) => {
      return request(z, bundle, {
        method: 'DELETE',
        path: `/api/v1/subjects/${encodeURIComponent(bundle.inputData.subject_id)}`,
      });
    },
    sample: { subject_id: 'cust-123', purged: 1 },
  },
};

const submitKbEntry = {
  key: 'submit_kb_entry',
  noun: 'KB Submission',
  display: {
    label: 'Submit Knowledge Base Entry',
    description: 'Propose a generalized entry for the curated UniMem Knowledge Base.',
  },
  operation: {
    inputFields: [
      { key: 'title', label: 'Title', type: 'string', required: true },
      { key: 'context_text', label: 'Context Text', type: 'text', required: true },
      { key: 'solution_text', label: 'Solution Text', type: 'text', required: true },
      { key: 'tags', label: 'Tags (CSV)', type: 'string', required: false },
      { key: 'agent_type', label: 'Agent Type', type: 'string', required: false },
      { key: 'rationale', label: 'Rationale', type: 'string', required: false },
      { key: 'idempotency_key', label: 'Idempotency Key', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = {
        title: d.title,
        context_text: d.context_text,
        solution_text: d.solution_text,
      };
      const tags = parseCsv(d.tags);
      if (tags.length) body.tags = tags;
      if (d.agent_type) body.agent_type = d.agent_type;
      if (d.rationale) body.rationale = d.rationale;
      if (d.idempotency_key) body.idempotency_key = d.idempotency_key;
      return request(z, bundle, { method: 'POST', path: '/api/v1/kb/submissions', body });
    },
    sample: { id: 'sub-1', status: 'pending' },
  },
};

const conversationAdd = {
  key: 'conversation_add',
  noun: 'Conversation Messages',
  display: {
    label: 'Add Conversation Messages (Gateway)',
    description: 'Store conversation messages with relative-date resolution on a Local Gateway.',
  },
  operation: {
    inputFields: [
      { key: 'session_id', label: 'Session ID', type: 'string', required: true },
      {
        key: 'messages',
        label: 'Messages (JSON Array)',
        type: 'text',
        required: true,
        default: '[{"role": "user", "content": ""}]',
      },
      { key: 'space', label: 'Space', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const parsedMessages = parseJson(d.messages, 'messages');
      if (parsedMessages !== undefined && !Array.isArray(parsedMessages)) {
        throw new Error('messages must be a JSON array');
      }
      const body = {
        space: d.space || d.session_id,
        session: d.session_id,
        messages: parsedMessages || [],
      };
      return request(z, bundle, { method: 'POST', path: '/v1/conversation/add', body });
    },
    sample: { session_id: 's1', added: 1 },
  },
};

const conversationDelete = {
  key: 'conversation_delete',
  noun: 'Conversation Session',
  display: {
    label: 'Delete Conversation Session (Gateway)',
    description: 'Delete one conversation session and its derived memory state on a Local Gateway.',
  },
  operation: {
    inputFields: [
      { key: 'session_id', label: 'Session ID', type: 'string', required: true },
      { key: 'space', label: 'Space', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      return request(z, bundle, {
        method: 'POST',
        path: '/v1/conversation/delete',
        body: {
          space: d.space || d.session_id,
          session: d.session_id,
        },
      });
    },
    sample: { space: 's1', session: 's1', deleted: 3 },
  },
};

const workingMemory = {
  key: 'working_memory',
  noun: 'Working Memory',
  display: {
    label: 'Assemble Working Memory (Gateway)',
    description: 'Assemble core blocks, rolling summary, recent turns, and recalled evidence.',
  },
  operation: {
    inputFields: [
      { key: 'session_id', label: 'Session ID', type: 'string', required: true },
      { key: 'query', label: 'Query', type: 'string', required: true },
      { key: 'budget', label: 'Token Budget', type: 'integer', required: false, default: '600' },
      { key: 'space', label: 'Space', type: 'string', required: false },
    ],
    perform: async (z, bundle) => {
      const d = bundle.inputData;
      const body = {
        space: d.space || d.session_id,
        session: d.session_id,
        question: d.query,
        budget: integerValue(d.budget, 'budget', 600),
      };
      return request(z, bundle, { method: 'POST', path: '/v1/working-memory', body });
    },
    sample: { session_id: 's1', context: 'Working memory block' },
  },
};

const freezeIncident = {
  key: 'freeze_incident',
  noun: 'Incident Snapshot',
  display: {
    label: 'Freeze Incident Evidence',
    description: 'Freeze tenant evidence under legal hold with a Merkle anchor (admin scope).',
  },
  operation: {
    inputFields: [
      { key: 'id', label: 'Incident ID', type: 'string', required: true },
      { key: 'valid_time', label: 'Valid Time (ISO 8601)', type: 'string', required: true },
    ],
    perform: async (z, bundle) => {
      return request(z, bundle, {
        method: 'POST',
        path: '/v1/incidents',
        body: { id: bundle.inputData.id, valid_time: bundle.inputData.valid_time },
      });
    },
    sample: { hold_id: 'h1', snapshot: { id: 'inc-1' } },
  },
};

const creates = [
  contributeTrace,
  amendTrace,
  voteTrace,
  deleteTrace,
  memoryTurn,
  putMemoryRecord,
  forgetMemoryRecord,
  addMemory,
  recordOutcome,
  holdoutAssign,
  learningAssign,
  learningDelivery,
  learningOutcome,
  learningConfigure,
  learningRun,
  learningRollback,
  addComment,
  assignTrace,
  tagTraceSubjects,
  purgeSubjectTraces,
  submitKbEntry,
  conversationAdd,
  conversationDelete,
  workingMemory,
  freezeIncident,
];

module.exports = Object.fromEntries(creates.map((item) => [item.key, item]));
