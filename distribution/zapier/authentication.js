const { request } = require('./lib/client');

const testAuth = async (z, bundle) => {
  const mode = bundle.authData.deploymentMode || 'hub';
  const path = mode === 'gateway' ? '/v1/whoami' : '/api/v1/whoami';
  return request(z, bundle, { method: 'GET', path });
};

module.exports = {
  type: 'custom',
  fields: [
    {
      key: 'deploymentMode',
      label: 'Deployment Mode',
      type: 'string',
      required: true,
      default: 'hub',
      choices: {
        hub: 'UniMem Hub (Cloud / Self-Hosted)',
        gateway: 'UniMem Local Gateway',
      },
      helpText: 'Select UniMem Hub or UniMem Local Gateway.',
    },
    {
      key: 'baseUrl',
      label: 'Base URL',
      type: 'string',
      required: true,
      default: 'https://hub.unimem.dev',
      placeholder: 'https://hub.unimem.dev',
      helpText: 'Base URL of your UniMem Hub or Local Gateway (no trailing slash).',
    },
    {
      key: 'apiKey',
      label: 'API Key / Bearer Token',
      type: 'password',
      required: true,
      helpText: 'UniMem Hub API key (unimem_...), OIDC JWT, or Local Gateway bearer token.',
    },
  ],
  test: testAuth,
  connectionLabel: '{{bundle.authData.deploymentMode}} ({{org_id}}{{actor}})',
};
