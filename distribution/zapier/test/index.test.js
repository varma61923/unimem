const http = require('node:http');
const zapier = require('zapier-platform-core');
const App = require('../index');

const appTester = zapier.createAppTester(App);

let server;
let baseUrl;
const requests = [];

beforeAll(async () => {
  server = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', (c) => chunks.push(c));
    req.on('end', () => {
      const raw = Buffer.concat(chunks).toString('utf8');
      let body = null;
      if (raw) {
        try {
          body = JSON.parse(raw);
        } catch (_e) {
          body = raw;
        }
      }
      requests.push({ method: req.method, url: req.url, headers: req.headers, body });
      res.setHeader('Content-Type', 'application/json');

      if (req.url.startsWith('/api/v1/whoami')) {
        res.end(JSON.stringify({ org_id: 'org-1', actor: 'api-key', scopes: ['read', 'write', 'admin'] }));
        return;
      }
      if (req.url.startsWith('/v1/whoami')) {
        res.end(JSON.stringify({ actor: 'gateway-token', mode: 'gateway' }));
        return;
      }
      if (req.url === '/api/v1/webhooks' && req.method === 'POST') {
        res.statusCode = 201;
        res.end(JSON.stringify({ id: 'wh-1', secret: 'sec-1', events: body.events || [] }));
        return;
      }
      if (req.url.startsWith('/api/v1/webhooks/') && req.method === 'DELETE') {
        res.end(JSON.stringify({ id: 'wh-1', deleted: true, enabled: false }));
        return;
      }
      if (req.url === '/api/v1/webhooks/events') {
        res.end(JSON.stringify({ events: [{ name: 'trace.created', description: 'Created' }] }));
        return;
      }
      if (req.url.startsWith('/api/v1/traces') && req.method === 'GET') {
        if (req.url.includes('/tr-1')) {
          res.end(JSON.stringify({ id: 'tr-1', title: 'Hydrated Trace', context_text: 'c', solution_text: 's' }));
          return;
        }
        res.end(JSON.stringify({ traces: [{ id: 'tr-1', title: 'Recent Trace', tags: ['ops'] }] }));
        return;
      }
      if (req.url === '/api/v1/traces/search') {
        res.end(JSON.stringify({ results: [{ id: 'tr-1', title: 'Match' }] }));
        return;
      }
      if (req.url === '/v1/memory/record-search') {
        res.end(JSON.stringify({ results: [{ id: 'rec-1', kind: 'fact', version: 1, payload: { text: 'hi' } }] }));
        return;
      }
      if (req.url === '/v1/memory/profile') {
        res.end(JSON.stringify({ static: [], dynamic: [{ id: 'd1', text: 'prefers json' }] }));
        return;
      }
      if (req.url.startsWith('/api/v1/market/listings')) {
        res.end(JSON.stringify({ listings: [{ id: 'l1', name: 'Listing 1' }] }));
        return;
      }
      if (req.url.startsWith('/api/v1/outcomes/fleet')) {
        res.end(JSON.stringify({ causal: { verdicts: [{ trace_id: 'tr-1', verdict: 'HELPS' }] } }));
        return;
      }
      if (req.url === '/api/v1/subjects/sub-1/traces') {
        res.end(JSON.stringify({ results: [{ id: 'tr-1', subject_ids: ['sub-1'] }] }));
        return;
      }
      res.end(JSON.stringify({ ok: true, id: 'obj-1', occasion_id: 'occ-1' }));
    });
  });

  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const addr = server.address();
  baseUrl = `http://127.0.0.1:${addr.port}`;
});

afterAll(async () => {
  await new Promise((resolve) => server.close(resolve));
});

beforeEach(() => {
  requests.length = 0;
});

const authBundle = (mode = 'hub', inputData = {}) => ({
  authData: {
    deploymentMode: mode,
    baseUrl,
    apiKey: 'unimem_test_secret',
  },
  inputData,
});

describe('zapier-unimem integration', () => {
  it('authenticates against both Hub and Local Gateway', async () => {
    const hubRes = await appTester(App.authentication.test, authBundle('hub'));
    expect(hubRes.org_id).toBe('org-1');
    const gwRes = await appTester(App.authentication.test, authBundle('gateway'));
    expect(gwRes.mode).toBe('gateway');
    expect(requests[0].headers.authorization).toBe('Bearer unimem_test_secret');
  });

  it('runs REST hook subscribe, perform with trace hydration, performList, and unsubscribe', async () => {
    const sub = await appTester(App.triggers.new_trace.operation.performSubscribe, {
      ...authBundle(),
      targetUrl: 'https://hooks.zapier.com/hooks/catch/1/2',
    });
    expect(sub.id).toBe('wh-1');

    const hookItems = await appTester(App.triggers.new_trace.operation.perform, {
      ...authBundle('hub', { hydrateTrace: true }),
      cleanedRequest: { event_id: 'ev-1', type: 'trace.created', data: { trace_id: 'tr-1' } },
    });
    expect(hookItems[0].trace.title).toBe('Hydrated Trace');

    const listed = await appTester(App.triggers.new_trace.operation.performList, authBundle());
    expect(listed[0].id).toBe('tr-1');

    const unsub = await appTester(App.triggers.new_trace.operation.performUnsubscribe, {
      ...authBundle(),
      subscribeData: { id: 'wh-1' },
    });
    expect(unsub.deleted).toBe(true);
  });

  it('executes every search action cleanly', async () => {
    const searchCases = [
      ['search_traces', { q: 'retry' }],
      ['get_trace', { trace_id: 'tr-1' }],
      ['search_memory_records', { query: 'hi', context: 'agent:a' }],
      ['get_profile', { context: 'user:alice' }],
      ['recall_memory', { query: 'retry' }],
      ['search_facts', { query: 'retry' }],
      ['gateway_recall', { query: 'retry' }],
      ['search_marketplace', { q: 'retry' }],
      ['search_commons', { query_signature: '[1,2,3]' }],
      ['get_learning_status', {}],
      ['get_fleet_outcomes', {}],
      ['get_account_usage', {}],
      ['get_working_set', {}],
      ['get_value_delivered', { value_per_occasion: 10 }],
      ['find_subject_traces', { subject_id: 'sub-1' }],
      ['conversation_recall', { query: 'hello', space: 's1' }],
    ];

    for (const [key, inputData] of searchCases) {
      const results = await appTester(App.searches[key].operation.perform, authBundle('hub', inputData));
      expect(Array.isArray(results)).toBe(true);
      expect(results.length).toBeGreaterThan(0);
    }
  });

  it('executes every create action cleanly', async () => {
    const createCases = [
      ['contribute_trace', { title: 't', context_text: 'c', solution_text: 's', tags: 'a,b' }],
      ['amend_trace', { trace_id: 'tr-1', title: 't2', outcome: '{"resolved":true}' }],
      ['vote_trace', { trace_id: 'tr-1', vote: 'up' }],
      ['delete_trace', { trace_id: 'tr-1' }],
      ['memory_turn', { session_id: 's1', query: 'q', context: 'user:alice' }],
      ['put_memory_record', { id: 'rec-1', kind: 'fact', text: 'fact text' }],
      ['forget_memory_record', { id: 'rec-1', reason: 'erasure' }],
      ['add_memory', { text: 'user prefers dark mode', memory_type: 'preference' }],
      ['record_outcome', { occasion_id: 'occ-1', succeeded: true }],
      ['holdout_assign', { occasion_id: 'occ-1', trace_ids: 'tr-1' }],
      ['learning_assign', { occasion_id: 'occ-1', memory_ids: 'tr-1' }],
      ['learning_delivery', { occasion_id: 'occ-1', payload: '{"delivered":["tr-1"]}' }],
      ['learning_outcome', { occasion_id: 'occ-1', payload: '{"succeeded":true}' }],
      ['learning_configure', { mode: 'adaptive' }],
      ['learning_run', { experiment_id: 'exp-1' }],
      ['learning_rollback', { experiment_id: 'exp-1', reason: 'regression' }],
      ['add_comment', { trace_id: 'tr-1', body: 'looks good' }],
      ['assign_trace', { trace_id: 'tr-1', user_id: 'u-1' }],
      ['tag_trace_subjects', { trace_id: 'tr-1', subject_ids: 'sub-1' }],
      ['purge_subject_traces', { subject_id: 'sub-1' }],
      ['submit_kb_entry', { title: 't', context_text: 'c', solution_text: 's' }],
      ['conversation_add', { session_id: 's1', messages: '[{"role":"user","content":"hi"}]' }],
      ['working_memory', { session_id: 's1', query: 'q' }],
      ['freeze_incident', { id: 'inc-1', valid_time: '2026-12-15T00:00:00Z' }],
    ];

    for (const [key, inputData] of createCases) {
      const result = await appTester(App.creates[key].operation.perform, authBundle('hub', inputData));
      expect(result).toBeTruthy();
      expect(typeof result).toBe('object');
      expect(Array.isArray(result)).toBe(false);
    }
  });
});
