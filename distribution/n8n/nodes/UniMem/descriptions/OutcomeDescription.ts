import type { INodeProperties } from 'n8n-workflow';

export const outcomeOperations: INodeProperties[] = [
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: {
			show: {
				resource: ['outcome'],
			},
		},
		options: [
			{
				name: 'Fleet',
				value: 'fleetOutcomes',
				description: 'Read observed fleet outcomes and causal integrity report',
				action: 'Get fleet outcomes',
			},
			{
				name: 'Holdout Assign',
				value: 'holdoutAssign',
				description: 'Assign eligible traces to randomized inject/withhold arms',
				action: 'Assign randomized holdout',
			},
			{
				name: 'Record Occasion',
				value: 'recordOutcome',
				description: 'Report whether an occasion succeeded to close the causal loop',
				action: 'Record occasion outcome',
			},
			{
				name: 'Value Delivered',
				value: 'valueDelivered',
				description: 'Read causal value delivered and signed value ledger',
				action: 'Get value delivered',
			},
			{
				name: 'Working Set',
				value: 'workingSet',
				description: 'Fetch proven high-lift memories for system-prompt pinning',
				action: 'Get proven working set',
			},
		],
		default: 'workingSet',
	},
];

export const outcomeFields: INodeProperties[] = [
	{
		displayName: 'Occasion ID',
		name: 'outcomeOccasionId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['outcome'],
				operation: ['holdoutAssign', 'recordOutcome'],
			},
		},
		description: 'Unique identifier for the work occasion',
	},
	{
		displayName: 'Trace IDs',
		name: 'traceIds',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['outcome'],
				operation: ['holdoutAssign'],
			},
		},
		description: 'Comma-separated trace UUIDs eligible on this occasion',
	},
	{
		displayName: 'Succeeded',
		name: 'occasionSucceeded',
		type: 'boolean',
		required: true,
		default: true,
		displayOptions: {
			show: {
				resource: ['outcome'],
				operation: ['recordOutcome'],
			},
		},
		description: 'Whether the task occasion succeeded',
	},
	{
		displayName: 'Additional Options',
		name: 'outcomeOptions',
		type: 'collection',
		placeholder: 'Add Option',
		default: {},
		displayOptions: {
			show: {
				resource: ['outcome'],
				operation: ['holdoutAssign', 'fleetOutcomes', 'workingSet', 'valueDelivered'],
			},
		},
		options: [
			{
				displayName: 'Agent Type',
				name: 'agentType',
				type: 'string',
				default: '',
				description: 'Optional agent type filter for Fleet Outcomes',
			},
			{
				displayName: 'Budget Chars',
				name: 'budgetChars',
				type: 'number',
				typeOptions: { minValue: 100 },
				default: 4000,
				description: 'Character budget for Working Set',
			},
			{
				displayName: 'Pinned Trace IDs',
				name: 'pinnedIds',
				type: 'string',
				default: '',
				description: 'Comma-separated working-set trace IDs excluded from randomization',
			},
			{
				displayName: 'Value Per Occasion',
				name: 'valuePerOccasion',
				type: 'number',
				default: 0,
				description: 'Monetary value per resolved occasion for Value Delivered',
			},
		],
	},
];
