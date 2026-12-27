import { lookup as systemLookup } from "node:dns";
import type { LookupAddress, LookupOptions } from "node:dns";
import { isIP } from "node:net";
import { Agent, buildConnector, fetch as undiciFetch } from "undici";

type LookupCallback = (err: NodeJS.ErrnoException | null, address: string | LookupAddress[], family?: number) => void;
export type LookupFunction = (hostname: string, options: LookupOptions, callback: LookupCallback) => void;

function ipv4Parts(address: string): number[] | null {
  if (isIP(address) !== 4) return null;
  return address.split(".").map((part) => Number(part));
}

function ipv6Groups(address: string): number[] | null {
  let value = address.split("%", 1)[0];
  if (isIP(value) !== 6) return null;
  if (value.includes(".")) {
    const colon = value.lastIndexOf(":");
    const octets = ipv4Parts(value.slice(colon + 1));
    if (octets === null) return null;
    const high = ((octets[0] << 8) | octets[1]).toString(16);
    const low = ((octets[2] << 8) | octets[3]).toString(16);
    value = `${value.slice(0, colon)}:${high}:${low}`;
  }
  const sides = value.split("::");
  if (sides.length > 2) return null;
  const parse = (side: string): number[] | null => {
    if (!side) return [];
    const groups = side.split(":").map((group) => Number.parseInt(group, 16));
    return groups.some((group) => !Number.isInteger(group) || group < 0 || group > 0xffff) ? null : groups;
  };
  const left = parse(sides[0]);
  const right = sides.length === 2 ? parse(sides[1]) : [];
  if (left === null || right === null) return null;
  if (sides.length === 1) return left.length === 8 ? left : null;
  const zeros = 8 - left.length - right.length;
  if (zeros < 1) return null;
  return [...left, ...Array<number>(zeros).fill(0), ...right];
}

export function isLinkLocalOrMetadataAddress(address: string): boolean {
  const cleaned = address.toLowerCase().split("%", 1)[0];
  const v4 = ipv4Parts(cleaned);
  if (v4 !== null) return v4[0] === 169 && v4[1] === 254;
  const v6 = ipv6Groups(cleaned);
  if (v6 === null) return false;
  const mapped = v6.slice(0, 5).every((group) => group === 0) && v6[5] === 0xffff;
  if (mapped) return v6[6] === 0xa9fe;
  if ((v6[0] & 0xffc0) === 0xfe80) return true;
  return v6.join(":") === [0xfd00, 0x0ec2, 0, 0, 0, 0, 0, 0x0254].join(":");
}

export function isLinkLocalOrMetadataHost(hostname: string): boolean {
  const host = hostname.toLowerCase().replace(/^\[|\]$/g, "");
  return isIP(host) !== 0 && isLinkLocalOrMetadataAddress(host);
}

function blockedAddressError(address: string): NodeJS.ErrnoException {
  const error = new Error(`refusing link-local or cloud-metadata resolved address ${address}`) as NodeJS.ErrnoException;
  error.code = "EPERM";
  return error;
}

function lookupError(callback: LookupCallback, options: LookupOptions, error: NodeJS.ErrnoException): void {
  if (options?.all) callback(error, []);
  else callback(error, "", 0);
}

function validateLookupResult(address: string | LookupAddress[]): void {
  const addresses = Array.isArray(address) ? address.map((entry) => entry.address) : [address];
  for (const resolved of addresses) {
    if (isLinkLocalOrMetadataAddress(resolved)) throw blockedAddressError(resolved);
  }
}

export function validatingLookupWith(system: LookupFunction = systemLookup as LookupFunction): LookupFunction {
  return (hostname, options, callback) => {
    system(hostname, options, (error, address, family) => {
      if (error !== null) {
        lookupError(callback, options, error);
        return;
      }
      let normalized: string | LookupAddress[] = address;
      let normalizedFamily = family;
      if (Array.isArray(address) && address.length === 0) {
        const empty = new Error(`gateway hostname ${hostname} resolved no usable addresses`) as NodeJS.ErrnoException;
        empty.code = "ENOTFOUND";
        lookupError(callback, options, empty);
        return;
      }
      if (options?.all && !Array.isArray(address)) {
        normalized = [{address, family: family ?? 0}];
      } else if (!options?.all && Array.isArray(address)) {
        normalized = address[0].address;
        normalizedFamily = address[0].family;
      }
      try {
        validateLookupResult(address);
      } catch (caught) {
        lookupError(callback, options, caught as NodeJS.ErrnoException);
        return;
      }
      callback(null, normalized, normalizedFamily);
    });
  };
}

export function createPinnedFetch(system: LookupFunction = systemLookup as LookupFunction): typeof globalThis.fetch {
  const connector = buildConnector({ lookup: validatingLookupWith(system) });
  const agent = new Agent({
    connect: connector,
    connections: 32,
    connectTimeout: 10_000,
    keepAliveTimeout: 60_000,
    keepAliveMaxTimeout: 60_000,
  });
  return ((input: Parameters<typeof undiciFetch>[0], init: Parameters<typeof undiciFetch>[1] = {}) =>
    undiciFetch(input, { ...init, redirect: "manual", dispatcher: agent })) as unknown as typeof globalThis.fetch;
}

export const pinnedFetch = createPinnedFetch();
