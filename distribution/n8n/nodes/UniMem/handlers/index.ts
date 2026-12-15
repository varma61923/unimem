import type { ResourceHandler } from './common';
import { executeCollaboration, executeWebhook } from './collaborationWebhook';
import { executeGateway } from './gateway';
import { executeGovernance } from './governance';
import { executeLearning, executeOutcome } from './learningOutcome';
import { executeMarketplace } from './marketplace';
import { executeMemory } from './memory';
import { executeTrace } from './trace';

export const RESOURCE_HANDLERS: Record<string, ResourceHandler> = {
	memory: (ctx, op, idx) => executeMemory.call(ctx, op, idx),
	trace: (ctx, op, idx) => executeTrace.call(ctx, op, idx),
	learning: (ctx, op, idx) => executeLearning.call(ctx, op, idx),
	outcome: (ctx, op, idx) => executeOutcome.call(ctx, op, idx),
	collaboration: (ctx, op, idx) => executeCollaboration.call(ctx, op, idx),
	marketplace: (ctx, op, idx) => executeMarketplace.call(ctx, op, idx),
	governance: (ctx, op, idx) => executeGovernance.call(ctx, op, idx),
	gateway: (ctx, op, idx) => executeGateway.call(ctx, op, idx),
	webhook: (ctx, op, idx) => executeWebhook.call(ctx, op, idx),
};
