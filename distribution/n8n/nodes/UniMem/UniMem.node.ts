import type {
	IDataObject,
	IExecuteFunctions,
	INodeExecutionData,
	INodeType,
	INodeTypeDescription,
	JsonObject,
} from 'n8n-workflow';
import { NodeApiError, NodeConnectionTypes, NodeOperationError } from 'n8n-workflow';

import {
	collaborationFields,
	collaborationOperations,
} from './descriptions/CollaborationDescription';
import { gatewayFields, gatewayOperations } from './descriptions/GatewayDescription';
import { governanceFields, governanceOperations } from './descriptions/GovernanceDescription';
import { learningFields, learningOperations } from './descriptions/LearningDescription';
import { marketplaceFields, marketplaceOperations } from './descriptions/MarketplaceDescription';
import { memoryFields, memoryOperations } from './descriptions/MemoryDescription';
import { outcomeFields, outcomeOperations } from './descriptions/OutcomeDescription';
import { traceFields, traceOperations } from './descriptions/TraceDescription';
import { webhookFields, webhookOperations } from './descriptions/WebhookDescription';
import { RESOURCE_HANDLERS } from './handlers';

export class UniMem implements INodeType {
	description: INodeTypeDescription = {
		displayName: 'UniMem',
		name: 'uniMem',
		icon: { light: 'file:unimem.svg', dark: 'file:unimem.dark.svg' },
		group: ['transform'],
		version: [1],
		subtitle: '={{$parameter["operation"] + ": " + $parameter["resource"]}}',
		description:
			'Interact with UniMem Hub and Local Gateway: governed memory, causal measurement, traces, learning experiments, marketplace, and compliance',
		defaults: {
			name: 'UniMem',
		},
		inputs: [NodeConnectionTypes.Main],
		outputs: [NodeConnectionTypes.Main],
		usableAsTool: true,
		credentials: [
			{
				name: 'uniMemApi',
				required: true,
			},
		],
		properties: [
			{
				displayName: 'Resource',
				name: 'resource',
				type: 'options',
				noDataExpression: true,
				options: [
					{ name: 'Collaboration', value: 'collaboration' },
					{ name: 'Gateway', value: 'gateway' },
					{ name: 'Governance', value: 'governance' },
					{ name: 'Learning', value: 'learning' },
					{ name: 'Marketplace & Common', value: 'marketplace' },
					{ name: 'Memory', value: 'memory' },
					{ name: 'Outcome & Value', value: 'outcome' },
					{ name: 'Trace', value: 'trace' },
					{ name: 'Webhook', value: 'webhook' },
				],
				default: 'memory',
			},
			...memoryOperations,
			...memoryFields,
			...traceOperations,
			...traceFields,
			...learningOperations,
			...learningFields,
			...outcomeOperations,
			...outcomeFields,
			...collaborationOperations,
			...collaborationFields,
			...marketplaceOperations,
			...marketplaceFields,
			...governanceOperations,
			...governanceFields,
			...gatewayOperations,
			...gatewayFields,
			...webhookOperations,
			...webhookFields,
		],
	};

	async execute(this: IExecuteFunctions): Promise<INodeExecutionData[][]> {
		const items = this.getInputData();
		const returnData: INodeExecutionData[] = [];

		for (let i = 0; i < items.length; i++) {
			try {
				const resource = this.getNodeParameter('resource', i) as string;
				const operation = this.getNodeParameter('operation', i) as string;
				const handler = RESOURCE_HANDLERS[resource];
				const responseData: IDataObject = handler ? await handler(this, operation, i) : {};

				returnData.push({
					json: responseData,
					pairedItem: { item: i },
				});
			} catch (error) {
				if (this.continueOnFail()) {
					returnData.push({
						json: { error: (error as Error).message },
						pairedItem: { item: i },
					});
					continue;
				}
				if (error instanceof NodeOperationError) {
					throw new NodeOperationError(this.getNode(), error as Error, { itemIndex: i });
				}
				throw new NodeApiError(this.getNode(), error as JsonObject, { itemIndex: i });
			}
		}

		return [returnData];
	}
}
