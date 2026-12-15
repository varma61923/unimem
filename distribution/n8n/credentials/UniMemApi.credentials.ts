import type {
	IAuthenticateGeneric,
	Icon,
	ICredentialTestRequest,
	ICredentialType,
	INodeProperties,
} from 'n8n-workflow';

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

	test: ICredentialTestRequest = {
		request: {
			baseURL: '={{$credentials.baseUrl.replace(/\\/+$/, "")}}',
			url: '={{$credentials.deploymentMode === "gateway" ? "/v1/whoami" : "/api/v1/whoami"}}',
			method: 'GET',
		},
	};
}
