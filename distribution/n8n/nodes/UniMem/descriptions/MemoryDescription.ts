import type { INodeProperties } from 'n8n-workflow';

export const memoryOperations: INodeProperties[] = [
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: {
			show: {
				resource: ['memory'],
			},
		},
		options: [
			{
				name: 'Add Fact (Gateway)',
				value: 'add',
				description: 'Extract and store durable facts from text on a Local Gateway',
				action: 'Add memory fact',
			},
			{
				name: 'Batch Add (Gateway)',
				value: 'batch',
				description: 'Ingest multiple memory items in one batch on a Local Gateway',
				action: 'Batch add memories',
			},
			{
				name: 'Check Action (Gateway)',
				value: 'checkAction',
				description: 'Evaluate an action against active memory policies on a Local Gateway',
				action: 'Check action policy',
			},
			{
				name: 'Forget Record',
				value: 'recordForget',
				description: 'Cryptographically erase a versioned memory record and its dependents',
				action: 'Forget a memory record',
			},
			{
				name: 'Get Profile',
				value: 'profile',
				description: 'Retrieve dynamic and static scoped profile attributes',
				action: 'Get memory profile',
			},
			{
				name: 'Propose (Gateway)',
				value: 'propose',
				description: 'Propose a memory candidate on a Local Gateway',
				action: 'Propose a memory',
			},
			{
				name: 'Put Record',
				value: 'recordPut',
				description: 'Store a versioned MemoryRecord with scope and provenance',
				action: 'Put a memory record',
			},
			{
				name: 'Reap Due Records',
				value: 'recordReapDue',
				description: 'Reap expired TTL memory records (requires admin scope)',
				action: 'Reap due memory records',
			},
			{
				name: 'Record Outcome (Gateway)',
				value: 'memoryOutcome',
				description: 'Report success or reward for a memory occasion on a Local Gateway',
				action: 'Record memory outcome',
			},
			{
				name: 'Reflect (Gateway)',
				value: 'reflect',
				description: 'Reflect and recall governed evidence with an occasion ID on a Local Gateway',
				action: 'Reflect on memory',
			},
			{
				name: 'Search Facts (Gateway)',
				value: 'search',
				description: 'Search scoped facts on a Local Gateway',
				action: 'Search memory facts',
			},
			{
				name: 'Search Records',
				value: 'recordSearch',
				description: 'Search versioned memory records by query and context scope',
				action: 'Search memory records',
			},
			{
				name: 'Team Read (Gateway)',
				value: 'teamRead',
				description: 'Read team-scoped memory on a Local Gateway',
				action: 'Read team memory',
			},
			{
				name: 'Turn',
				value: 'turn',
				description: 'Capture a conversational turn and retrieve governed profile and lessons',
				action: 'Process a memory turn',
			},
		],
		default: 'turn',
	},
];

export const memoryFields: INodeProperties[] = [
	{
		displayName: 'Session ID',
		name: 'sessionId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['turn'],
			},
		},
		description: 'Unique conversation or workflow session identifier',
	},
	{
		displayName: 'Query',
		name: 'query',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['turn', 'reflect', 'search', 'recordSearch'],
			},
		},
		description: 'Query or prompt text to retrieve relevant memories for',
	},
	{
		displayName: 'Text',
		name: 'text',
		type: 'string',
		typeOptions: { rows: 4 },
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['add', 'propose'],
			},
		},
		description: 'Text content to extract or store into memory',
	},
	{
		displayName: 'Evidence Source IDs',
		name: 'proposeSources',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['propose'],
			},
		},
		placeholder: 'fact-ID-1,fact-ID-2',
		description: 'Comma-separated evidence fact or record IDs that justify this proposal',
	},
	{
		displayName: 'Record ID',
		name: 'recordId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['recordPut', 'recordForget'],
			},
		},
		description: 'Unique identifier for the versioned memory record',
	},
	{
		displayName: 'Record Kind',
		name: 'recordKind',
		type: 'options',
		options: [
			{ name: 'Directive', value: 'directive' },
			{ name: 'Entity', value: 'entity' },
			{ name: 'Episode', value: 'episode' },
			{ name: 'Fact', value: 'fact' },
			{ name: 'Lesson', value: 'lesson' },
			{ name: 'Observation', value: 'observation' },
			{ name: 'Profile', value: 'profile' },
		],
		default: 'fact',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['recordPut'],
			},
		},
		description: 'Kind of versioned memory record',
	},
	{
		displayName: 'Record Version',
		name: 'recordVersion',
		type: 'number',
		typeOptions: { minValue: 1 },
		default: 1,
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['recordPut'],
			},
		},
		description: 'Monotonic record version (1 for new records)',
	},
	{
		displayName: 'Record Payload (JSON)',
		name: 'recordPayloadJson',
		type: 'json',
		required: true,
		default: '{"text": ""}',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['recordPut'],
			},
		},
		description: 'JSON object payload for the MemoryRecord (e.g. {"text": "..."})',
	},
	{
		displayName: 'Erasure Reason',
		name: 'erasureReason',
		type: 'string',
		required: true,
		default: 'user_requested',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['recordForget'],
			},
		},
		description: 'Audit reason for erasing the memory record',
	},
	{
		displayName: 'Occasion ID',
		name: 'occasionId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['memoryOutcome'],
			},
		},
		description: 'Occasion identifier returned by Reflect',
	},
	{
		displayName: 'Succeeded',
		name: 'succeeded',
		type: 'boolean',
		default: true,
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['memoryOutcome'],
			},
		},
		description: 'Whether the task using recalled memory succeeded',
	},
	{
		displayName: 'Team Fact IDs',
		name: 'teamIdentityIds',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['teamRead'],
			},
		},
		placeholder: 'fact-ID-1,fact-ID-2',
		description: 'Comma-separated fact IDs admitted into the team-memory read set',
	},
	{
		displayName: 'Team Space',
		name: 'teamSpace',
		type: 'string',
		default: 'default',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['teamRead'],
			},
		},
		description: 'Team-memory isolation space to read from',
	},
	{
		displayName: 'Tool Name',
		name: 'actionTool',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['checkAction'],
			},
		},
		description: 'Tool or action identifier to evaluate against active memory policies',
	},
	{
		displayName: 'Batch Items (JSON)',
		name: 'batchItemsJson',
		type: 'json',
		required: true,
		default: '[{"text": ""}]',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['batch'],
			},
		},
		description: 'JSON array of items to add in batch',
	},
	{
		displayName: 'Action Tags',
		name: 'actionTags',
		type: 'string',
		default: '',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: ['checkAction'],
			},
		},
		placeholder: 'deployment,production',
		description: 'Optional comma-separated action tags used by memory policy checks',
	},
	{
		displayName: 'Context Scope Labels',
		name: 'contextLabels',
		type: 'string',
		default: '',
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: [
					'turn',
					'profile',
					'recordPut',
					'recordSearch',
					'recordForget',
					'add',
					'reflect',
					'search',
					'memoryOutcome',
					'batch',
					'propose',
					'checkAction',
					'teamRead',
				],
			},
		},
		placeholder: 'user:alice,agent:support',
		description: 'Comma-separated scope labels (e.g. user:alice,agent:support,session:s1)',
	},
	{
		displayName: 'Additional Options',
		name: 'memoryOptions',
		type: 'collection',
		placeholder: 'Add Option',
		default: {},
		displayOptions: {
			show: {
				resource: ['memory'],
				operation: [
					'turn',
					'profile',
					'recordSearch',
					'recordReapDue',
					'add',
					'reflect',
					'search',
					'memoryOutcome',
				],
			},
		},
		options: [
			{
				displayName: 'Budget',
				name: 'budget',
				type: 'number',
				typeOptions: { minValue: 0, maxValue: 8000 },
				default: 600,
				description: 'Token budget for recalled context',
			},
			{
				displayName: 'Event',
				name: 'event',
				type: 'string',
				default: '',
				description: 'Lifecycle event name (e.g. SessionEnd) for Turn',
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
				displayName: 'Memory Type',
				name: 'memoryType',
				type: 'options',
				options: [
					{ name: 'Environment', value: 'environment' },
					{ name: 'General', value: 'general' },
					{ name: 'Identity', value: 'identity' },
					{ name: 'Personal Opinion', value: 'personal-opinion' },
					{ name: 'Preference', value: 'preference' },
					{ name: 'Procedure', value: 'procedure' },
					{ name: 'Temporary', value: 'temporary' },
				],
				default: 'general',
				description:
					'Memory classification for Add Fact; only Temporary and Environment have automatic TTL expiry',
			},
			{
				displayName: 'Payload (JSON)',
				name: 'payloadJson',
				type: 'json',
				default: '{}',
				description: 'Optional JSON payload for Turn lifecycle events',
			},
			{
				displayName: 'Query',
				name: 'optionalQuery',
				type: 'string',
				default: '',
				description: 'Optional query filter for Profile',
			},
			{
				displayName: 'Reward',
				name: 'reward',
				type: 'number',
				typeOptions: { minValue: 0, maxValue: 1, numberPrecision: 3 },
				default: 1,
				description: 'Continuous reward (0..1) when recording outcome',
			},
			{
				displayName: 'Turn Text',
				name: 'turnText',
				type: 'string',
				default: '',
				description: 'User utterance or note to capture during Turn',
			},
			{
				displayName: 'Use Reward Instead of Succeeded',
				name: 'useReward',
				type: 'boolean',
				default: false,
				description: 'Whether to send continuous reward instead of boolean succeeded',
			},
		],
	},
];
