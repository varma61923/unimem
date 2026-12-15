import type { INodeProperties } from 'n8n-workflow';

export const collaborationOperations: INodeProperties[] = [
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: {
			show: {
				resource: ['collaboration'],
			},
		},
		options: [
			{
				name: 'Add Comment',
				value: 'addComment',
				description: 'Add a review comment to a trace (requires OIDC user bearer)',
				action: 'Add comment to trace',
			},
			{
				name: 'Assign Trace',
				value: 'assignTrace',
				description: 'Assign trace review ownership to a user (requires OIDC user bearer)',
				action: 'Assign a trace',
			},
			{
				name: 'List Comments',
				value: 'listComments',
				description: 'List all review comments on a trace',
				action: 'List trace comments',
			},
			{
				name: 'List Notifications',
				value: 'listNotifications',
				description: 'List inbox notifications (requires OIDC user bearer)',
				action: 'List notifications',
			},
			{
				name: 'Mark Notification Read',
				value: 'markNotificationRead',
				description: 'Mark an inbox notification as read (requires OIDC user bearer)',
				action: 'Mark notification read',
			},
			{
				name: 'Unassign Trace',
				value: 'unassignTrace',
				description: 'Clear trace review ownership (requires OIDC user bearer)',
				action: 'Unassign a trace',
			},
		],
		default: 'listComments',
	},
];

export const collaborationFields: INodeProperties[] = [
	{
		displayName: 'Trace ID',
		name: 'collabTraceId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['collaboration'],
				operation: ['addComment', 'listComments', 'assignTrace', 'unassignTrace'],
			},
		},
		description: 'UUID of the trace',
	},
	{
		displayName: 'Comment Body',
		name: 'commentBody',
		type: 'string',
		typeOptions: { rows: 3 },
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['collaboration'],
				operation: ['addComment'],
			},
		},
		description: 'Review comment text',
	},
	{
		displayName: 'Assignee User ID',
		name: 'assigneeUserId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['collaboration'],
				operation: ['assignTrace'],
			},
		},
		description: 'UUID of the user to assign',
	},
	{
		displayName: 'Notification ID',
		name: 'notificationId',
		type: 'string',
		required: true,
		default: '',
		displayOptions: {
			show: {
				resource: ['collaboration'],
				operation: ['markNotificationRead'],
			},
		},
		description: 'UUID of the notification to mark read',
	},
	{
		displayName: 'Unread Only',
		name: 'unreadOnly',
		type: 'boolean',
		default: false,
		displayOptions: {
			show: {
				resource: ['collaboration'],
				operation: ['listNotifications'],
			},
		},
		description: 'Whether to return only unread notifications',
	},
];
