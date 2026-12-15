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
		displayName: 'Payload (JSON)',
		name: 'learningPayloadJson',
		type: 'json',
		default: '{}',
		displayOptions: {
			show: {
				resource: ['learning'],
				operation: ['delivery', 'learningOutcome'],
			},
		},
		description: 'Additional JSON payload fields required by the learning contract',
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
				operation: ['status', 'configure', 'assign', 'rollback'],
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
