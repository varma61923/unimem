const crypto = require('node:crypto');
const http = require('node:http');
const zapier = require('zapier-platform-core');
const App = require('../index');
const { createValidatingLookup, normalizeBaseUrl, request } = require('../lib/client');

const appTester = zapier.createAppTester(App);

let server;
let baseUrl;
const requests = [];
let webhookList = [];
let redirectProfile = false;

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
      if (req.url.startsWith('/api/v1/webhooks') && req.method === 'GET' && !req.url.includes('/events')) {
        res.end(JSON.stringify({ webhooks: webhookList }));
        return;
      }
      if (req.url.startsWith('/api/v1/webhooks/') && req.method === 'PATCH') {
        const id = decodeURIComponent(req.url.split('/api/v1/webhooks/')[1]);
        const endpoint = webhookList.find((item) => item.id === id);
        if (endpoint) {
          Object.assign(endpoint, body || {});
          res.end(JSON.stringify({ ...endpoint }));
        } else {
          res.statusCode = 404;
          res.end(JSON.stringify({ error: 'not_found' }));
        }
        return;
      }
      if (req.url.startsWith('/api/v1/webhooks/') && req.url.endsWith('/rotate') && req.method === 'POST') {
        res.end(JSON.stringify({ secret: 'rotated-secret' }));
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
        if (redirectProfile) {
          res.statusCode = 302;
          res.setHeader('Location', '/v1/memory/profile-final');
          res.end('{}');
        } else {
          res.end(JSON.stringify({ static: [], dynamic: [{ id: 'd1', text: 'prefers json' }] }));
        }
        return;
      }
      if (req.url === '/v1/memory/profile-final') {
        res.end(JSON.stringify({ static: [], dynamic: [{ id: 'd1', text: 'redirected' }] }));
        return;
      }
      if (req.url.startsWith('/api/v1/market/listings')) {
        res.end(JSON.stringify({ listings: [{ id: 'l1', name: 'Listing 1' }] }));
        return;
      }
      if (req.url.startsWith('/api/v1/outcomes/fleet')) {
        res.end(JSON.stringify({ causal: { effects: [{ trace_id: 'tr-1', verdict: 'HELPS', n_injected: 12, n_withheld: 10 }] } }));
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
  webhookList = [];
  redirectProfile = false;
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

    const envelope = { event_id: 'ev-1', type: 'trace.created', data: { trace_id: 'tr-1' } };
    const rawBody = JSON.stringify(envelope);
    const timestamp = Math.floor(Date.now() / 1000);
    const signature = crypto.createHmac('sha256', 'sec-1').update(`${timestamp}.${rawBody}`, 'utf8').digest('hex');
    const signedHook = {
      ...authBundle('hub', { hydrateTrace: true }),
      subscribeData: sub,
      cleanedRequest: envelope,
      rawRequest: {
        content: rawBody,
        headers: { 'Http-X-Unimem-Signature': `t=${timestamp},v1=${signature}` },
      },
    };
    const hookItems = await appTester(App.triggers.new_trace.operation.perform, signedHook);
    expect(hookItems[0].trace.title).toBe('Hydrated Trace');

    await expect(
      appTester(App.triggers.new_trace.operation.perform, {
        ...signedHook,
        rawRequest: {
          content: rawBody,
          headers: { 'Http-X-Unimem-Signature': `t=${timestamp},v1=deadbeef` },
        },
      }),
    ).rejects.toThrow('Invalid UniMem webhook signature');

    const listed = await appTester(App.triggers.new_trace.operation.performList, authBundle());
    expect(listed[0].id).toBe('tr-1');

    const unsub = await appTester(App.triggers.new_trace.operation.performUnsubscribe, {
      ...authBundle(),
      subscribeData: { id: 'wh-1' },
    });
    expect(unsub.deleted).toBe(true);
  });

  it('reuses and re-enables an existing webhook for the same Zap hook URL', async () => {
    webhookList.push({
      id: 'wh-existing',
      events: ['trace.created'],
      enabled: false,
      matches_url: true,
      destination: 'https://hooks.zapier.com/[redacted]',
    });

    const sub = await appTester(App.triggers.new_trace.operation.performSubscribe, {
      ...authBundle(),
      targetUrl: 'https://hooks.zapier.com/hooks/catch/1/2',
    });

    expect(sub.id).toBe('wh-existing');
    expect(sub.secret).toBe('rotated-secret');
    expect(webhookList[0].enabled).toBe(true);
    expect(requests.some((r) => r.method === 'PATCH' && r.url === '/api/v1/webhooks/wh-existing')).toBe(true);
    expect(requests.some((r) => r.method === 'POST' && r.url === '/api/v1/webhooks')).toBe(false);
    expect(requests.some((r) => r.method === 'POST' && r.url === '/api/v1/webhooks/wh-existing/rotate')).toBe(true);
  });

  it('polls memory records newest-first for Zapier deduplication', async () => {
    const results = await appTester(App.triggers.new_memory_record.operation.perform, {
      ...authBundle(),
      inputData: { query: '', limit: 20 },
    });

    expect(Array.isArray(results)).toBe(true);
    const search = requests.find((r) => r.url === '/v1/memory/record-search');
    expect(search.body.tail).toBe(true);
  });

  it('executes Hub search actions cleanly', async () => {
    const searchCases = [
      ['search_traces', { q: 'retry' }],
      ['get_trace', { trace_id: 'tr-1' }],
      ['search_memory_records', { query: 'hi', context: 'agent:a' }],
      ['get_profile', { context: 'user:alice' }],
      ['search_marketplace', { q: 'retry' }],
      ['search_commons', { query_signature: '[1,2,3]' }],
      ['get_learning_status', {}],
      ['get_fleet_outcomes', {}],
      ['get_account_usage', {}],
      ['get_working_set', {}],
      ['get_value_delivered', { value_per_occasion: 10 }],
      ['find_subject_traces', { subject_id: 'sub-1' }],
    ];

    for (const [key, inputData] of searchCases) {
      const results = await appTester(App.searches[key].operation.perform, authBundle('hub', inputData));
      expect(Array.isArray(results)).toBe(true);
      expect(results.length).toBeGreaterThan(0);
    }
  });

  it('executes Local Gateway search actions cleanly and rejects Hub-only paths', async () => {
    const searchCases = [
      ['search_memory_records', { query: 'hi', context: 'agent:a' }],
      ['get_profile', { context: 'user:alice' }],
      ['recall_memory', { query: 'retry' }],
      ['search_facts', { query: 'retry' }],
      ['gateway_recall', { query: 'retry' }],
      ['get_learning_status', {}],
      ['conversation_recall', { query: 'hello', space: 's1' }],
    ];

    for (const [key, inputData] of searchCases) {
      const results = await appTester(App.searches[key].operation.perform, authBundle('gateway', inputData));
      expect(Array.isArray(results)).toBe(true);
      expect(results.length).toBeGreaterThan(0);
    }

    await expect(appTester(App.searches.search_traces.operation.perform, authBundle('gateway', { q: 'x' }))).rejects.toThrow(
      'available only on UniMem Hub',
    );
    await expect(appTester(App.searches.recall_memory.operation.perform, authBundle('hub', { query: 'x' }))).rejects.toThrow(
      'available only on a UniMem Local Gateway',
    );
  });

  it('executes Hub create actions cleanly', async () => {
    const createCases = [
      ['contribute_trace', { title: 't', context_text: 'c', solution_text: 's', tags: 'a,b' }],
      ['amend_trace', { trace_id: 'tr-1', title: 't2', outcome: '{"resolved":true}' }],
      ['vote_trace', { trace_id: 'tr-1', vote: 'up' }],
      ['delete_trace', { trace_id: 'tr-1' }],
      ['memory_turn', { session_id: 's1', query: 'q', context: 'user:alice' }],
      ['put_memory_record', { id: 'rec-1', kind: 'fact', text: 'fact text' }],
      ['forget_memory_record', { id: 'rec-1', reason: 'erasure' }],
      ['record_outcome', { occasion_id: 'occ-1', succeeded: true }],
      ['holdout_assign', { occasion_id: 'occ-1', trace_ids: 'tr-1' }],
      ['learning_assign', { occasion_id: 'occ-1', memory_ids: 'tr-1' }],
      ['learning_delivery', { occasion_id: 'occ-1', memory_ids: 'tr-1' }],
      ['learning_outcome', { occasion_id: 'occ-1', outcome_type: 'succeeded', succeeded: true }],
      ['learning_configure', { mode: 'adaptive' }],
      ['learning_run', { experiment_id: 'exp-1' }],
      ['learning_rollback', { experiment_id: 'exp-1', reason: 'regression' }],
      ['add_comment', { trace_id: 'tr-1', body: 'looks good' }],
      ['assign_trace', { trace_id: 'tr-1', user_id: 'u-1' }],
      ['tag_trace_subjects', { trace_id: 'tr-1', subject_ids: 'sub-1' }],
      ['purge_subject_traces', { subject_id: 'sub-1' }],
      ['submit_kb_entry', { title: 't', context_text: 'c', solution_text: 's' }],
      ['freeze_incident', { id: 'inc-1', valid_time: '2026-12-15T00:00:00Z' }],
    ];

    for (const [key, inputData] of createCases) {
      const result = await appTester(App.creates[key].operation.perform, authBundle('hub', inputData));
      expect(result).toBeTruthy();
      expect(typeof result).toBe('object');
      expect(Array.isArray(result)).toBe(false);
    }
  });

  it('executes Local Gateway create actions cleanly and targets outcome automatically', async () => {
    const createCases = [
      ['memory_turn', { session_id: 's1', query: 'q', context: 'user:alice' }],
      ['put_memory_record', { id: 'rec-1', kind: 'fact', text: 'fact text' }],
      ['forget_memory_record', { id: 'rec-1', reason: 'erasure' }],
      ['add_memory', { text: 'user prefers dark mode', memory_type: 'preference' }],
      ['record_outcome', { occasion_id: 'occ-1', succeeded: true }],
      ['learning_assign', { occasion_id: 'occ-1', memory_ids: 'tr-1' }],
      ['learning_delivery', { occasion_id: 'occ-1', memory_ids: 'tr-1' }],
      ['learning_outcome', { occasion_id: 'occ-1', outcome_type: 'reward', reward: 0.75 }],
      ['learning_configure', { mode: 'adaptive' }],
      ['learning_run', { experiment_id: 'exp-1' }],
      ['learning_rollback', { experiment_id: 'exp-1', reason: 'regression' }],
      ['conversation_add', { session_id: 's1', messages: '[{"role":"user","content":"hi"}]' }],
      ['conversation_delete', { session_id: 's1' }],
      ['working_memory', { session_id: 's1', query: 'q' }],
    ];

    for (const [key, inputData] of createCases) {
      const result = await appTester(App.creates[key].operation.perform, authBundle('gateway', inputData));
      expect(result).toBeTruthy();
      expect(typeof result).toBe('object');
      expect(Array.isArray(result)).toBe(false);
    }

    const outcomeRequest = requests.find((r) => r.url === '/v1/memory/outcome');
    expect(outcomeRequest).toBeTruthy();
    expect(outcomeRequest.body).toMatchObject({ occasion_id: 'occ-1', succeeded: true });
    const rewardRequest = requests.find((r) => r.url === '/v1/learning/outcome');
    expect(rewardRequest.body).toMatchObject({ occasion_id: 'occ-1', reward: 0.75 });
    expect(rewardRequest.body).not.toHaveProperty('succeeded');

    await expect(
      appTester(App.creates.contribute_trace.operation.perform, authBundle('gateway', { title: 't', context_text: 'c', solution_text: 's' })),
    ).rejects.toThrow('available only on UniMem Hub');
    await expect(
      appTester(App.creates.conversation_add.operation.perform, authBundle('hub', { session_id: 's1', messages: '[]' })),
    ).rejects.toThrow('available only on a UniMem Local Gateway');
  });

  it('refuses redirects instead of forwarding bearer credentials across them', async () => {
    redirectProfile = true;
    await expect(appTester(App.searches.get_profile.operation.perform, authBundle('gateway', { context: 'user:alice' }))).rejects.toThrow();
    expect(requests.some((r) => r.url === '/v1/memory/profile-final')).toBe(false);
  });

  it('validates deployment base URLs before credentials are attached', () => {
    expect(normalizeBaseUrl('http://127.0.0.1:8787/')).toBe('http://127.0.0.1:8787');
    expect(normalizeBaseUrl('https://hub.example.com/unimem/')).toBe('https://hub.example.com/unimem');
    for (const url of [
      'ftp://127.0.0.1',
      'http://hub.example.com',
      'https://user:pass@hub.example.com',
      'https://hub.example.com/?next=internal',
      'https://169.254.169.254',
      'https://0xa9fea9fe',
      'https://[fd00:ec2::254]',
    ]) {
      expect(() => normalizeBaseUrl(url)).toThrow();
    }
  });

  it('validates every connect-time DNS answer and wires the validating agents into requests', async () => {
    const lookupOnce = (lookup, hostname) =>
      new Promise((resolve, reject) => {
        lookup(hostname, {}, (error, address, family) => (error ? reject(error) : resolve({ address, family })));
      });
    const unsafeSystemLookup = (_hostname, options, callback) => {
      expect(options.all).toBe(true);
      callback(null, [
        { address: '203.0.113.10', family: 4 },
        { address: '169.254.169.254', family: 4 },
      ]);
    };
    await expect(lookupOnce(createValidatingLookup(unsafeSystemLookup), 'hub.example.com')).rejects.toThrow(
      'link-local or cloud-metadata',
    );

    const safeSystemLookup = (_hostname, _options, callback) => {
      callback(null, [
        { address: '203.0.113.10', family: 4 },
        { address: '203.0.113.11', family: 4 },
      ]);
    };
    await expect(lookupOnce(createValidatingLookup(safeSystemLookup), 'hub.example.com')).resolves.toEqual({
      address: '203.0.113.10',
      family: 4,
    });

    let captured;
    const z = {
      request: async (options) => {
        captured = options;
        return { data: { ok: true } };
      },
    };
    await expect(
      request(z, authBundle('gateway'), { method: 'GET', path: '/v1/memory/profile' }),
    ).resolves.toEqual({ ok: true });
    expect(captured.redirect).toBe('manual');
    expect(typeof captured.agent).toBe('function');
  });

  it('preserves empty input values instead of letting the platform silently drop them', () => {
    expect(App.flags).toMatchObject({ cleanInputData: false });
  });

  it('accepts whitespace-padded signature headers and rejects trailing timestamp garbage', () => {
    const { verifyWebhookSignature } = require('../lib/hooks');
    const secret = 'whsec_test';
    const content = JSON.stringify({ event_id: 'evt-1' });
    const ts = Math.floor(Date.now() / 1000);
    const sig = crypto.createHmac('sha256', secret).update(`${ts}.${content}`).digest('hex');

    expect(() =>
      verifyWebhookSignature({
        subscribeData: { secret },
        rawRequest: { content, headers: { 'X-UniMem-Signature': `t=${ts}, v1=${sig}` } },
      }),
    ).not.toThrow();

    expect(() =>
      verifyWebhookSignature({
        subscribeData: { secret },
        rawRequest: { content, headers: { 'X-UniMem-Signature': `t=${ts}abc, v1=${sig}` } },
      }),
    ).toThrow('timestamp');
  });

  it('blocks obfuscated IPv6 metadata addresses and path-traversal segments', () => {
    const { encodePathSegment } = require('../lib/client');
    expect(() => normalizeBaseUrl('https://[::169.254.169.254]')).toThrow('link-local');
    expect(() => normalizeBaseUrl('https://[64:ff9b::169.254.169.254]')).toThrow('link-local');
    expect(() => normalizeBaseUrl('https://[2002:a9fe:a9fe::1]')).toThrow('link-local');
    expect(() => encodePathSegment('..', 'trace_id')).toThrow('path segment');
    expect(() => encodePathSegment('.', 'trace_id')).toThrow('path segment');
    expect(() => encodePathSegment('', 'trace_id')).toThrow('path segment');
  });
});
