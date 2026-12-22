/**
 * Live end-to-end tests: the real Zapier app code (appTester) against a real
 * UniMem Hub and a real UniMem gateway.
 *
 * Enabled with UNIMEM_LIVE=1. Defaults target the docker-compose integrations
 * deployment (deploy/docker-compose.integrations.yml):
 *   UNIMEM_LIVE_HUB_URL        default http://127.0.0.1:8420
 *   UNIMEM_LIVE_API_KEY        provisioned by the orchestrator (required)
 *   UNIMEM_LIVE_GATEWAY_URL    default http://127.0.0.1:8787
 *   UNIMEM_LIVE_GATEWAY_TOKEN  default unimem-integrations-gateway-token-123456
 *   UNIMEM_LIVE_CALLBACK_PORT  port for the local webhook receiver (default 9898)
 *
 * The webhook test is the real thing: the trigger subscribes a Hub webhook
 * pointing at a listener on this machine (reachable from the containers via
 * host.docker.internal, which the deployment allowlists), a real trace is
 * contributed, Hub delivers the event, and the trigger's HMAC verification
 * runs against Hub's actual signed bytes.
 */
const crypto = require('node:crypto');
const http = require('node:http');
const zapier = require('zapier-platform-core');
const App = require('../index');

const appTester = zapier.createAppTester(App);

const LIVE = process.env.UNIMEM_LIVE === '1';
const HUB_URL = process.env.UNIMEM_LIVE_HUB_URL || 'http://127.0.0.1:8420';
const API_KEY = process.env.UNIMEM_LIVE_API_KEY || '';
const GATEWAY_URL = process.env.UNIMEM_LIVE_GATEWAY_URL || 'http://127.0.0.1:8787';
const GATEWAY_TOKEN = process.env.UNIMEM_LIVE_GATEWAY_TOKEN || 'unimem-integrations-gateway-token-123456';
const CALLBACK_PORT = Number(process.env.UNIMEM_LIVE_CALLBACK_PORT || 9898);

const describeLive = LIVE && API_KEY ? describe : describe.skip;

const hubAuth = { deploymentMode: 'hub', baseUrl: HUB_URL, apiKey: API_KEY };
const gatewayAuth = { deploymentMode: 'gateway', baseUrl: GATEWAY_URL, apiKey: GATEWAY_TOKEN };

describeLive('live zapier app against real deployment', () => {
  jest.setTimeout(90000);

  test('authentication test succeeds against real hub whoami', async () => {
    const result = await appTester(App.authentication.test, { authData: { ...hubAuth } });
    expect(result).toBeTruthy();
    expect(result.org_id || result.actor).toBeTruthy();
  });

  test('authentication test succeeds against real gateway whoami', async () => {
    const result = await appTester(App.authentication.test, { authData: { ...gatewayAuth } });
    expect(result).toBeTruthy();
  });

  test('contribute_trace creates a real trace that search_traces finds', async () => {
    const marker = `zapier-live-${crypto.randomUUID().slice(0, 8)}`;
    const created = await appTester(App.creates.contribute_trace.operation.perform, {
      authData: { ...hubAuth },
      inputData: {
        title: marker,
        context_text: 'the integration test needed a realistic problem context',
        solution_text: 'pin exact dependency versions and verify with a live round trip',
        tags: 'live,zapier',
      },
    });
    expect(created).toBeTruthy();
    expect(created.id).toBeTruthy();

    // The search path is eventually consistent on the hub; allow brief settle time.
    let found = false;
    for (let attempt = 0; attempt < 10 && !found; attempt += 1) {
      const results = await appTester(App.searches.search_traces.operation.perform, {
        authData: { ...hubAuth },
        inputData: { q: marker, limit: 5 },
      });
      const rows = Array.isArray(results) ? results : (results && results.traces) || [];
      found = rows.some((row) => (row.title === marker) || (row.id === created.id));
      if (!found) await new Promise((r) => setTimeout(r, 1000));
    }
    expect(found).toBe(true);
  });

  test('new_trace trigger subscribes, receives a real signed webhook, verifies HMAC, unsubscribes', async () => {
    const trigger = App.triggers.new_trace;
    expect(trigger).toBeTruthy();

    const received = [];
    const server = http.createServer((req, res) => {
      const chunks = [];
      req.on('data', (c) => chunks.push(c));
      req.on('end', () => {
        const headers = {};
        for (const [k, v] of Object.entries(req.headers)) headers[`Http-${k}`] = v;
        received.push({
          content: Buffer.concat(chunks).toString('utf8'),
          headers,
          method: req.method,
          querystring: '',
        });
        res.setHeader('Content-Type', 'application/json');
        res.end('{}');
      });
    });
    await new Promise((resolve) => server.listen(CALLBACK_PORT, '0.0.0.0', resolve));

    let subscribeData;
    try {
      subscribeData = await appTester(trigger.operation.performSubscribe, {
        authData: { ...hubAuth },
        targetUrl: `http://host.docker.internal:${CALLBACK_PORT}/zapier-hook`,
        inputData: {},
      });
      expect(subscribeData).toBeTruthy();

      // Cause a real event through the app itself.
      await appTester(App.creates.contribute_trace.operation.perform, {
        authData: { ...hubAuth },
        inputData: {
          title: `zapier-hook-probe-${crypto.randomUUID().slice(0, 8)}`,
          context_text: 'webhook probe context',
          solution_text: 'webhook probe solution',
        },
      });

      const deadline = Date.now() + 40000;
      while (!received.length && Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 500));
      }
      expect(received.length).toBeGreaterThan(0);

      // The trigger verifies the signature over Hub's exact bytes: any tampering
      // or transport corruption fails here.
      const items = await appTester(trigger.operation.perform, {
        authData: { ...hubAuth },
        subscribeData,
        inputData: {},
        rawRequest: received[0],
        cleanedRequest: { content: received[0].content, headers: received[0].headers },
      });
      expect(Array.isArray(items)).toBe(true);
      expect(items.length).toBeGreaterThan(0);
    } finally {
      try {
        if (subscribeData) {
          await appTester(trigger.operation.performUnsubscribe, {
            authData: { ...hubAuth },
            subscribeData,
          });
        }
      } catch (_e) { /* best effort teardown */ }
      server.close();
    }
  });

  test('a tampered webhook payload is rejected by the real verification path', async () => {
    const trigger = App.triggers.new_trace;
    const forged = {
      content: JSON.stringify({ id: 'evt', type: 'trace.created', data: {} }),
      headers: { 'Http-x-unimem-signature': 't=1,v1=deadbeef' },
      method: 'POST',
      querystring: '',
    };
    await expect(appTester(trigger.operation.perform, {
      authData: { ...hubAuth },
      subscribeData: { secret: 'some-secret' },
      inputData: {},
      rawRequest: forged,
      cleanedRequest: { content: forged.content, headers: forged.headers },
    })).rejects.toThrow();
  });
});
