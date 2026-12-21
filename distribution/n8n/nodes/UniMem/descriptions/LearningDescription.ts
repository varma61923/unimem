import type { INodeProperties } from 'n8n-workflow';

export const learningOperations: INodeProperties[] = [
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: {
			show: {
				resource: ['learning'],
			},
		},
		options: [
			{
				name: 'Assign',
				value: 'assign',
				description: 'Persist a randomized learning assignment for an occasion',
				action: 'Assign learning experiment',
			},
			{
				name: 'Capabilities',
				value: 'capabilities',
				description: 'Discover versioned measured-learning capabilities',
				action: 'Get learning capabilities',
			},
			{
				name: 'Configure',
				value: 'configure',
				description: 'Start a measured-learning experiment configuration (admin)',
				action: 'Configure learning experiment',
			},
			{
				name: 'Delivery',
				value: 'delivery',
				description: 'Record which candidate memories were delivered on an occasion',
				action: 'Record learning delivery',
			},
			{
				name: 'Outcome',
				value: 'learningOutcome',
				description: 'Report outcome evidence for a learning occasion',
				action: 'Report learning outcome',
			},
			{
				name: 'Rollback',
				value: 'rollback',
				description: 'Restore a previous delivery policy revision (admin)',
				action: 'Rollback learning policy',
			},
			{
				name: 'Run',
				value: 'run',
				description: 'Evaluate accepted learning evidence for an experiment (admin)',
				action: 'Run learning evaluation',
			},
			{
				name: 'Status',
				value: 'status',
				description: 'Read current measured-learning status and delivery policy',
				action: 'Get learning status',
			},
		],
		default: 'status',
	},
];

export const learningFields: INodeProperties[] = [
	{
		displayName: 'Mode',
		name: 'learningMode',
		type: 'options',
		options: [
			{ name: 'Adaptive', value: 'adaptive' },
			{ name: 'Observe', value: 'observe' },
			{ name: 'Off', value: 'off' },
		],
		default: 'adaptive',
		required: true,
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['configure'],
			},
		},
		description: 'Learning experiment mode',
	},
	{
		displayName: 'Experiment ID',
		name: 'experimentId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['run', 'rollback'],
			},
		},
		description: 'Pinned experiment identifier',
	},
	{
		displayName: 'Occasion ID',
		name: 'learningOccasionId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['assign', 'delivery', 'learningOutcome'],
			},
		},
		description: 'Unique occasion identifier',
	},
	{
		displayName: 'Memory IDs',
		name: 'memoryIds',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['assign'],
			},
		},
		description: 'Comma-separated list of candidate memory IDs',
	},
	{
		displayName: 'Reason',
		name: 'rollbackReason',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['rollback'],
			},
		},
		description: 'Operator reason for policy rollback',
	},
	{
		displayName: 'Delivered Memory IDs',
		name: 'deliveredMemoryIds',
		type: 'string',
		default: '',
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['delivery'],
			},
		},
		placeholder: 'memory-1,memory-2',
		description:
			'Comma-separated memory IDs actually delivered for this assignment. Leave blank to record an empty delivery.',
	},
	{
		displayName: 'Outcome Type',
		name: 'learningOutcomeType',
		type: 'options',
		options: [
			{ name: 'Succeeded', value: 'succeeded' },
			{ name: 'Reward', value: 'reward' },
			{ name: 'Metrics', value: 'metrics' },
		],
		default: 'succeeded',
		required: true,
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['learningOutcome'],
			},
		},
		description: 'The single outcome measurement type accepted by the learning contract',
	},
	{
		displayName: 'Succeeded',
		name: 'learningSucceeded',
		type: 'boolean',
		default: true,
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['learningOutcome'],
				learningOutcomeType: ['succeeded'],
			},
		},
		description: 'Whether the occasion succeeded',
	},
	{
		displayName: 'Reward',
		name: 'learningReward',
		type: 'number',
		typeOptions: { minValue: 0, maxValue: 1, numberPrecision: 3 },
		default: 1,
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['learningOutcome'],
				learningOutcomeType: ['reward'],
			},
		},
		description: 'Continuous reward from 0 to 1',
	},
	{
		displayName: 'Metrics (JSON)',
		name: 'learningMetricsJson',
		type: 'json',
		default: '{}',
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['learningOutcome'],
				learningOutcomeType: ['metrics'],
			},
		},
		description: 'Named numeric metrics scored by the experiment utility',
	},
	{
		displayName: 'Context Scope Labels',
		name: 'learningContext',
		type: 'string',
		default: '',
		displayOptions: {
			show: {
				resource: ['learning'],
			},
		},
		placeholder: 'agent:support,user:alice',
		description: 'Comma-separated scope labels',
	},
	{
		displayName: 'Additional Options',
		name: 'learningOptions',
		type: 'collection',
		placeholder: 'Add Option',
		default: {},
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['status', 'configure', 'assign', 'delivery', 'learningOutcome', 'rollback'],
			},
		},
		options: [
			{
				displayName: 'Decision Revision',
				name: 'decisionRevision',
				type: 'number',
				default: 0,
				description: 'Optional decision revision number for Rollback',
			},
			{
				displayName: 'Experiment ID',
				name: 'optionalExperimentId',
				type: 'string',
				default: '',
				description: 'Optional pinned experiment ID for Status or Assign',
			},
			{
				displayName: 'Holdout Rate',
				name: 'holdoutRate',
				type: 'number',
				typeOptions: { minValue: 0.05, maxValue: 0.95, numberPrecision: 2 },
				default: 0.5,
				description: 'Fraction of occasions withheld for Configure',
			},
			{
				displayName: 'Min Arm Observations',
				name: 'minArm',
				type: 'number',
				typeOptions: { minValue: 10, maxValue: 10000 },
				default: 10,
				description: 'Minimum observations per arm for Configure',
			},
			{
				displayName: 'Task Context',
				name: 'taskContext',
				type: 'string',
				default: '',
				description: 'Task context string for Assign',
			},
			{
				displayName: 'Utility (JSON)',
				name: 'utilityJson',
				type: 'json',
				default: '',
				description: 'Optional utility specification JSON for Configure',
			},
		],
	},
];
