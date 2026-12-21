import type { INodeProperties } from 'n8n-workflow';

export const gatewayOperations: INodeProperties[] = [
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: {
			show: {
				resource: ['gateway'],
			},
		},
		options: [
			{
				name: 'Conversation Add',
				value: 'conversationAdd',
				description: 'Store conversation turns on a Local Gateway with relative-date resolution',
				action: 'Add conversation messages',
			},
			{
				name: 'Conversation Delete',
				value: 'conversationDelete',
				description: 'Delete one conversation session and its derived memory state',
				action: 'Delete conversation session',
			},
			{
				name: 'Conversation Recall',
				value: 'conversationRecall',
				description: 'Recall dated conversation turns relevant to a query on a Local Gateway',
				action: 'Recall conversation turns',
			},
			{
				name: 'Conversation Sessions',
				value: 'conversationSessions',
				description: 'List conversation sessions with turn counts and summary state',
				action: 'List conversation sessions',
			},
			{
				name: 'Conversation Summarize',
				value: 'conversationSummarize',
				description: 'Fold new turns into a rolling session summary',
				action: 'Summarize conversation',
			},
			{
				name: 'Episode',
				value: 'episode',
				description: 'Record a multimodal episode on a Local Gateway',
				action: 'Record multimodal episode',
			},
			{
				name: 'Ledger Digest',
				value: 'ledgerDigest',
				description: 'Get Markdown digest of recent causal ledger outcomes',
				action: 'Get ledger digest',
			},
			{
				name: 'Ledger Executive',
				value: 'ledgerExecutive',
				description: 'Get proven value, harm withdrawn, and lift per injected token',
				action: 'Get executive ledger',
			},
			{
				name: 'Palace',
				value: 'palace',
				description: 'Get memory palace overview, attention, and suggestions',
				action: 'Get memory palace',
			},
			{
				name: 'Recall',
				value: 'recall',
				description: 'Recall eligible memories under causal holdout measurement',
				action: 'Recall memories',
			},
			{
				name: 'Status',
				value: 'gatewayStatus',
				description: 'Get Local Gateway experiment and proof progress',
				action: 'Get gateway status',
			},
			{
				name: 'Working Memory',
				value: 'workingMemory',
				description: 'Assemble core blocks, rolling summary, recent turns, and recalled evidence',
				action: 'Get working memory context',
			},
		],
		default: 'workingMemory',
	},
];

export const gatewayFields: INodeProperties[] = [
	{
		displayName: 'Session ID',
		name: 'gwSessionId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['gateway'],
				operation: ['conversationAdd', 'conversationDelete', 'conversationSummarize', 'workingMemory'],
			},
		},
		description: 'Conversation session identifier',
	},
	{
		displayName: 'Messages (JSON)',
		name: 'messagesJson',
		type: 'json',
		required: true,
		default: '[{"role": "user", "content": ""}]',
		displayOptions: {
			show: {
				resource: ['gateway'],
				operation: ['conversationAdd'],
			},
		},
		description: 'Array of {role, content} message objects',
	},
	{
		displayName: 'Query',
		name: 'gwQuery',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['gateway'],
				operation: ['conversationRecall', 'recall', 'workingMemory'],
			},
		},
		description: 'Task or question to recall relevant context for',
	},
	{
		displayName: 'Episode (JSON)',
		name: 'episodeJson',
		type: 'json',
		required: true,
		default: '{"summary": ""}',
		displayOptions: {
			show: {
				resource: ['gateway'],
				operation: ['episode'],
			},
		},
		description: 'Multimodal episode JSON payload',
	},
	{
		displayName: 'Additional Options',
		name: 'gatewayOptions',
		type: 'collection',
		placeholder: 'Add Option',
		default: {},
		displayOptions: {
			show: {
				resource: ['gateway'],
				operation: [
					'conversationAdd',
					'conversationDelete',
					'conversationRecall',
					'conversationSummarize',
					'conversationSessions',
					'workingMemory',
					'recall',
					'ledgerDigest',
				],
			},
		},
		options: [
			{
				displayName: 'Budget',
				name: 'budget',
				type: 'number',
				typeOptions: { minValue: 50, maxValue: 8000 },
				default: 600,
				description: 'Token budget for Conversation Recall and Working Memory',
			},
			{
				displayName: 'Days',
				name: 'days',
				type: 'number',
				typeOptions: { minValue: 1, maxValue: 365 },
				default: 7,
				description: 'Number of days for Ledger Digest',
			},
			{
				displayName: 'Limit',
				name: 'limit',
				type: 'number',
				typeOptions: { minValue: 1, maxValue: 200 },
				default: 50,
				description: 'Max number of results to return',
			},
			{
				displayName: 'Occasion ID',
				name: 'occasionId',
				type: 'string',
				default: '',
				description: 'Occasion ID for measured Recall',
			},
			{
				displayName: 'Space',
				name: 'space',
				type: 'string',
				default: '',
				description: 'Conversation space namespace',
			},
			{
				displayName: 'Top K',
				name: 'topK',
				type: 'number',
				typeOptions: { minValue: 1, maxValue: 50 },
				default: 5,
				description: 'Maximum store memory candidates for measured Recall',
			},
		],
	},
];
