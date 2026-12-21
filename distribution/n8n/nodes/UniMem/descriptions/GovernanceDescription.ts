import type { INodeProperties } from 'n8n-workflow';

export const governanceOperations: INodeProperties[] = [
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: {
			show: {
				resource: ['governance'],
			},
		},
		options: [
			{
				name: 'Account Usage',
				value: 'accountUsage',
				description: 'Read plan entitlements, trace counts, and agent usage',
				action: 'Get account usage',
			},
			{
				name: 'Export Subject Data',
				value: 'exportSubject',
				description: 'Export GDPR/HIPAA Data Subject Access copy (admin)',
				action: 'Export subject data',
			},
			{
				name: 'Find Traces by Subject',
				value: 'findBySubject',
				description: 'Find traces explicitly tagged with a data subject ID',
				action: 'Find traces by subject',
			},
			{
				name: 'Incident Freeze',
				value: 'incidentFreeze',
				description: 'Freeze tenant evidence under legal hold (admin)',
				action: 'Freeze incident evidence',
			},
			{
				name: 'Incident Pack',
				value: 'incidentPack',
				description: 'Export a signed regulator evidence pack for an incident',
				action: 'Export incident pack',
			},
			{
				name: 'Incident Timeline',
				value: 'incidentTimeline',
				description: 'Read a frozen incident timeline snapshot',
				action: 'Get incident timeline',
			},
			{
				name: 'OTLP Ingest',
				value: 'otlpIngest',
				description: 'Ingest OTLP/JSON spans as traces',
				action: 'Ingest OTLP spans',
			},
			{
				name: 'Policy Operation',
				value: 'policyOperation',
				description: 'Inspect, diff, certify, review, or activate finite memory policies (admin)',
				action: 'Run policy operation',
			},
			{
				name: 'Purge Subject Traces',
				value: 'purgeSubject',
				description: 'Permanently delete all traces tagged with a data subject ID (admin)',
				action: 'Purge subject traces',
			},
			{
				name: 'Tag Trace Subjects',
				value: 'tagSubjects',
				description: 'Set data-subject IDs on a trace for privacy compliance',
				action: 'Tag trace subjects',
			},
			{
				name: 'Transparency Consistency',
				value: 'transparencyConsistency',
				description: 'Export Merkle consistency proof between two tree sizes',
				action: 'Get transparency consistency proof',
			},
			{
				name: 'Transparency Head',
				value: 'transparencyHead',
				description: 'Read signed tenant Merkle transparency head',
				action: 'Get transparency head',
			},
			{
				name: 'Transparency Proof',
				value: 'transparencyProof',
				description: 'Export Merkle inclusion proof for a leaf index',
				action: 'Get transparency inclusion proof',
			},
			{
				name: 'Who Am I',
				value: 'whoami',
				description: 'Inspect authenticated org ID, actor, and scopes',
				action: 'Get caller identity',
			},
		],
		default: 'accountUsage',
	},
];

export const governanceFields: INodeProperties[] = [
	{
		displayName: 'Trace ID',
		name: 'govTraceId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['tagSubjects'],
			},
		},
		description: 'UUID of the trace to tag',
	},
	{
		displayName: 'Subject IDs',
		name: 'subjectIds',
		type: 'string',
		default: '',
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['tagSubjects'],
			},
		},
		description: 'Comma-separated data subject IDs (leave empty to clear tags)',
	},
	{
		displayName: 'Subject ID',
		name: 'subjectId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['findBySubject', 'exportSubject', 'purgeSubject'],
			},
		},
		description: 'Data subject identifier',
	},
	{
		displayName: 'Policy Operation',
		name: 'policyOp',
		type: 'options',
		options: [
			{ name: 'Activate', value: 'activate' },
			{ name: 'Certify', value: 'certify' },
			{ name: 'Current', value: 'current' },
			{ name: 'Diff', value: 'diff' },
			{ name: 'Review', value: 'review' },
		],
		default: 'current',
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['policyOperation'],
			},
		},
		description: 'Finite memory policy operation to execute',
	},
	{
		displayName: 'Policy Body (JSON)',
		name: 'policyBodyJson',
		type: 'json',
		default: '{}',
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['policyOperation'],
			},
		},
		description: 'JSON request body for policy diff, certify, review, or activate',
	},
	{
		displayName: 'Incident ID',
		name: 'incidentId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['incidentFreeze', 'incidentTimeline', 'incidentPack'],
			},
		},
		description: 'Alphanumeric/hyphen/underscore incident identifier',
	},
	{
		displayName: 'Valid Time (ISO 8601)',
		name: 'incidentValidTime',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['incidentFreeze'],
			},
		},
		placeholder: '2026-12-15T00:00:00Z',
		description: 'ISO 8601 timestamp with timezone for the incident freeze',
	},
	{
		displayName: 'Regime',
		name: 'regime',
		type: 'string',
		default: 'eu-ai-act',
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['incidentTimeline', 'incidentPack'],
			},
		},
		description: 'Evidence control mapping regime (e.g. eu-ai-act)',
	},
	{
		displayName: 'Leaf Index',
		name: 'leafIndex',
		type: 'number',
		typeOptions: { minValue: 0 },
		required: true,
		default: 0,
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['transparencyProof'],
			},
		},
		description: 'Zero-based Merkle transparency log leaf index',
	},
	{
		displayName: 'From Tree Size',
		name: 'fromTreeSize',
		type: 'number',
		typeOptions: { minValue: 0 },
		required: true,
		default: 0,
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['transparencyConsistency'],
			},
		},
		description: 'Pinned older Merkle tree size',
	},
	{
		displayName: 'To Tree Size',
		name: 'toTreeSize',
		type: 'number',
		typeOptions: { minValue: 0 },
		default: 0,
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['transparencyConsistency'],
			},
		},
		description: 'Newer tree size (0 or omitted defaults to latest)',
	},
	{
		displayName: 'OTLP Export (JSON)',
		name: 'otlpJson',
		type: 'json',
		required: true,
		default: '{"resourceSpans": []}',
		displayOptions: {
			show: {
				resource: ['governance'],
				operation: ['otlpIngest'],
			},
		},
		description: 'OTLP/JSON ExportTraceServiceRequest payload',
	},
];
