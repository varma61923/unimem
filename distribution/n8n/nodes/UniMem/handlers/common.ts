import type { IDataObject, IExecuteFunctions } from 'n8n-workflow';
import { NodeOperationError } from 'n8n-workflow';

import { encodePathSegment, parseCsv, parseJsonInput } from '../GenericFunctions';

export type ResourceHandler = (
	context: IExecuteFunctions,
	operation: string,
	itemIndex: number,
) => Promise<IDataObject>;

export function buildContextList(raw: unknown): string[] | undefined {
	const items = parseCsv(raw);
	return items.length > 0 ? items : undefined;
}

export function encodedParam(
	context: IExecuteFunctions,
	name: string,
	itemIndex: number,
): string {
	try {
		return encodePathSegment(context.getNodeParameter(name, itemIndex), name);
	} catch (error) {
		throw new NodeOperationError(context.getNode(), error instanceof Error ? error.message : String(error), {
			itemIndex,
		});
	}
}

export function requireJsonObject(
	context: IExecuteFunctions,
	raw: unknown,
	fieldName: string,
	itemIndex: number,
): IDataObject {
	const parsed = parseJsonInput(context, raw, fieldName, itemIndex);
	if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
		throw new NodeOperationError(context.getNode(), `${fieldName} must be a JSON object`, {
			itemIndex,
		});
	}
	return parsed as IDataObject;
}

export function requireJsonArray(
	context: IExecuteFunctions,
	raw: unknown,
	fieldName: string,
	itemIndex: number,
): IDataObject[] {
	const parsed = parseJsonInput(context, raw, fieldName, itemIndex);
	if (!Array.isArray(parsed)) {
		throw new NodeOperationError(context.getNode(), `${fieldName} must be a JSON array`, {
			itemIndex,
		});
	}
	return parsed as unknown as IDataObject[];
}

export function optionalJsonObject(
	context: IExecuteFunctions,
	raw: unknown,
	fieldName: string,
	itemIndex: number,
): IDataObject | undefined {
	const parsed = parseJsonInput(context, raw, fieldName, itemIndex);
	if (parsed === undefined) {
		return undefined;
	}
	if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
		throw new NodeOperationError(context.getNode(), `${fieldName} must be a JSON object`, {
			itemIndex,
		});
	}
	return Object.keys(parsed).length > 0 ? (parsed as IDataObject) : undefined;
}

export function setIfTruthy(
	target: IDataObject,
	source: IDataObject,
	mapping: ReadonlyArray<readonly [sourceKey: string, targetKey: string]>,
): void {
	for (const [sourceKey, targetKey] of mapping) {
		if (source[sourceKey]) {
			target[targetKey] = source[sourceKey];
		}
	}
}
