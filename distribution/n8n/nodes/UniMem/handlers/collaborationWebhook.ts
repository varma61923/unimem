import type { IDataObject, IExecuteFunctions } from 'n8n-workflow';

import { parseCsv, uniMemRequest } from '../GenericFunctions';
import { encodedParam } from './common';

export async function executeCollaboration(
	this: IExecuteFunctions,
	operation: string,
	i: number,
): Promise<IDataObject> {
	switch (operation) {
		case 'addComment': {
			const id = encodedParam(this, 'collabTraceId', i);
			return uniMemRequest(this, 'POST', `/api/v1/traces/${id}/comments`, {
				body: { body: this.getNodeParameter('commentBody', i) as string },
				itemIndex: i,
			});
		}
		case 'listComments':
			return uniMemRequest(
				this,
				'GET',
				`/api/v1/traces/${encodedParam(this, 'collabTraceId', i)}/comments`,
				{ itemIndex: i },
			);
		case 'assignTrace':
			return uniMemRequest(
				this,
				'POST',
				`/api/v1/traces/${encodedParam(this, 'collabTraceId', i)}/assign`,
				{
					body: { user_id: this.getNodeParameter('assigneeUserId', i) as string },
					itemIndex: i,
				},
			);
		case 'unassignTrace':
			return uniMemRequest(
				this,
				'DELETE',
				`/api/v1/traces/${encodedParam(this, 'collabTraceId', i)}/assign`,
				{ itemIndex: i },
			);
		case 'listNotifications':
			return uniMemRequest(this, 'GET', '/api/v1/notifications', {
				qs: { unread_only: this.getNodeParameter('unreadOnly', i, false) as boolean },
				itemIndex: i,
			});
		case 'markNotificationRead':
			return uniMemRequest(
				this,
				'POST',
				`/api/v1/notifications/${encodedParam(this, 'notificationId', i)}/read`,
				{ itemIndex: i },
			);
		default:
			return {};
	}
}

export async function executeWebhook(
	this: IExecuteFunctions,
	operation: string,
	i: number,
): Promise<IDataObject> {
	switch (operation) {
		case 'listWebhookEvents':
			return uniMemRequest(this, 'GET', '/api/v1/webhooks/events', { itemIndex: i });
		case 'listWebhooks':
			return uniMemRequest(this, 'GET', '/api/v1/webhooks', { itemIndex: i });
		case 'createWebhook': {
			const body: IDataObject = { url: this.getNodeParameter('webhookUrl', i) as string };
			const eventsList = parseCsv(this.getNodeParameter('webhookEvents', i, ''));
			if (eventsList.length) body.events = eventsList;
			return uniMemRequest(this, 'POST', '/api/v1/webhooks', { body, itemIndex: i });
		}
		case 'deleteWebhook':
			return uniMemRequest(
				this,
				'DELETE',
				`/api/v1/webhooks/${encodedParam(this, 'webhookEndpointId', i)}`,
				{ itemIndex: i },
			);
		case 'rotateWebhook':
			return uniMemRequest(
				this,
				'POST',
				`/api/v1/webhooks/${encodedParam(this, 'webhookEndpointId', i)}/rotate`,
				{ itemIndex: i },
			);
		default:
			return {};
	}
}
