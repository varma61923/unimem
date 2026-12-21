import type {
	IAuthenticateGeneric,
	Icon,
	ICredentialTestFunction,
	ICredentialType,
	INodeProperties,
} from 'n8n-workflow';

import {
	formatBaseUrl,
	parseBaseUrl,
	type UniMemCredentials,
} from '../nodes/UniMem/GenericFunctions';

export class UniMemApi implements ICredentialType {
	name = 'uniMemApi';

	displayName = 'UniMem API';

	icon: Icon = {
		light: 'file:../nodes/UniMem/unimem.svg',
		dark: 'file:../nodes/UniMem/unimem.dark.svg',
	};

	documentationUrl = 'https://github.com/varma61923/unimem/tree/main/distribution/n8n#credentials';

	properties: INodeProperties[] = [
		{
			displayName: 'Deployment Mode',
			name: 'deploymentMode',
			type: 'options',
			options: [
				{
					name: 'UniMem Hub (Cloud / Self-Hosted)',
					value: 'hub',
				},
				{
					name: 'UniMem Local Gateway',
					value: 'gateway',
				},
			],
			default: 'hub',
			description: 'Whether to target a UniMem Hub server or a local UniMem Gateway instance',
		},
		{
			displayName: 'Base URL',
			name: 'baseUrl',
			type: 'string',
			default: 'https://hub.unimem.dev',
			required: true,
			placeholder: 'https://hub.unimem.dev or http://127.0.0.1:8787',
			description: 'Base URL of the UniMem Hub or Local Gateway (without trailing slash)',
		},
		{
			displayName: 'API Key / Bearer Token',
			name: 'apiKey',
			type: 'string',
			typeOptions: { password: true },
			default: '',
			required: true,
			description: 'UniMem Hub API key (unimem_...), OIDC JWT, or Local Gateway bearer token',
		},
	];

	authenticate: IAuthenticateGeneric = {
		type: 'generic',
		properties: {
			headers: {
				Authorization: '=Bearer {{$credentials.apiKey}}',
			},
		},
	};

	test: ICredentialTestFunction = async function (credential) {
		try {
			const data = credential.data as unknown as UniMemCredentials;
			const parsed = parseBaseUrl(String(data.baseUrl || ''));
			const path = data.deploymentMode === 'gateway' ? '/v1/whoami' : '/api/v1/whoami';
			const url = `${formatBaseUrl(parsed)}${path}`;
			if (typeof this.helpers.getSecureEgressFilter === 'function') {
				const egressValidation = await this.helpers.getSecureEgressFilter('enforced').validateUrl(url);
				if (!egressValidation.ok) {
					throw egressValidation.error;
				}
			}
			// eslint-disable-next-line @n8n/community-nodes/no-deprecated-workflow-functions
			await this.helpers.request({
				method: 'GET',
				uri: url,
				json: true,
				followRedirect: false,
				timeout: 30_000,
				headers: {
					Authorization: `Bearer ${data.apiKey}`,
				},
			});
			return { status: 'OK', message: 'Connection successful' };
		} catch (error) {
			return {
				status: 'Error',
				message: error instanceof Error ? error.message : String(error),
			};
		}
	};
}
