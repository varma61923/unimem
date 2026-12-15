import type { INodeProperties } from 'n8n-workflow';

export const webhookOperations: INodeProperties[] = [
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: {
			show: {
				resource: ['webhook'],
			},
		},
		options: [
			{
				name: 'Create',
				value: 'createWebhook',
				description: 'Register an outbound webhook endpoint (admin)',
				action: 'Create a webhook',
			},
			{
				name: 'Delete',
				value: 'deleteWebhook',
				description: 'Disable an outbound webhook endpoint (admin)',
				action: 'Delete a webhook',
			},
			{
				name: 'List',
				value: 'listWebhooks',
				description: 'List registered outbound webhook endpoints (admin)',
				action: 'List webhooks',
			},
			{
				name: 'List Event Types',
				value: 'listWebhookEvents',
				description: 'List supported outbound webhook event types',
				action: 'List webhook event types',
			},
			{
				name: 'Rotate Secret',
				value: 'rotateWebhook',
				description: 'Rotate an outbound webhook signing secret (admin)',
				action: 'Rotate webhook secret',
			},
		],
		default: 'listWebhooks',
	},
];

export const webhookFields: INodeProperties[] = [
	{
		displayName: 'Target URL',
		name: 'webhookUrl',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['webhook'],
				operation: ['createWebhook'],
			},
		},
		placeholder: 'https://example.com/hooks/unimem',
		description: 'HTTPS URL to deliver signed UniMem events to',
	},
	{
		displayName: 'Events',
		name: 'webhookEvents',
		type: 'string',
		default: '',
		displayOptions: {
			show: {
				resource: ['webhook'],
				operation: ['createWebhook'],
			},
		},
		placeholder: 'trace.created,experiment.verdict',
		description: 'Comma-separated event names (leave empty to subscribe to all events)',
	},
	{
		displayName: 'Endpoint ID',
		name: 'webhookEndpointId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['webhook'],
				operation: ['deleteWebhook', 'rotateWebhook'],
			},
		},
		description: 'UUID of the webhook endpoint',
	},
];
