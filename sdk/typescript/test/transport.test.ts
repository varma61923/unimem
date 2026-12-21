import assert from "node:assert/strict";
import http from "node:http";
import {test} from "node:test";

import {
  createPinnedFetch,
  isLinkLocalOrMetadataAddress,
  isLinkLocalOrMetadataHost,
  validatingLookupWith,
  type LookupFunction,
} from "../src/transport.js";

test("canonical and embedded link-local and cloud-metadata IP forms fail closed", () => {
  for (const address of [
    "169.254.169.254",
    "169.254.0.1",
    "fe80::1",
    "fe90::1",
    "fea0::1",
    "feb0::1",
    "fd00:ec2::254",
    "fd00:0ec2:0:0::0254",
    "::ffff:169.254.169.254",
    "::ffff:a9fe:a9fe",
  ]) {
    assert.equal(isLinkLocalOrMetadataAddress(address), true, address);
  }
  assert.equal(isLinkLocalOrMetadataHost("[fd00:0ec2:0:0::0254]"), true);
  assert.equal(isLinkLocalOrMetadataAddress("10.0.0.8"), false);
  assert.equal(isLinkLocalOrMetadataAddress("127.0.0.1"), false);
  assert.equal(isLinkLocalOrMetadataAddress("2001:4860:4860::8888"), false);
});

test("every address in a DNS answer is validated before any of it can be dialed", () => {
  const system: LookupFunction = (_hostname, _options, callback) => {
    callback(null, [
      {address: "127.0.0.1", family: 4},
      {address: "169.254.169.254", family: 4},
    ]);
  };
  validatingLookupWith(system)("example.test", {all: true}, (error) => {
    assert.match(String(error), /link-local|cloud-metadata/);
  });
});

test("the pinned transport rejects a rebinding answer without opening a connection", async () => {
  let lookups = 0;
  const rebind: LookupFunction = (_hostname, _options, callback) => {
    lookups += 1;
    callback(null, "169.254.169.254", 4);
  };
  const transport = createPinnedFetch(rebind);
  await assert.rejects(
    () => transport("http://gateway.example.test/v1/memory/status"),
    (error: unknown) => {
      const cause = error instanceof Error ? error.cause : undefined;
      assert.match(`${String(error)} ${String(cause)}`, /link-local|cloud-metadata/);
      return true;
    },
  );
  assert.equal(lookups, 1);
});

test("the pinned transport dials the validated DNS answer while preserving the origin host", async () => {
  const server = http.createServer((request, response) => {
    assert.equal(request.headers.host?.startsWith("gateway.example.test"), true);
    response.shouldKeepAlive = false;
    response.writeHead(203, {"content-type": "application/json"});
    response.end(JSON.stringify({ok: true}));
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const lookup: LookupFunction = (_hostname, _options, callback) => callback(null, "127.0.0.1", 4);
  try {
    const address = server.address();
    if (address === null || typeof address === "string") throw new Error("test server has no TCP port");
    const response = await createPinnedFetch(lookup)(`http://gateway.example.test:${address.port}/v1/memory/status`);
    assert.equal(response.status, 203);
    assert.deepEqual(await response.json(), {ok: true});
  } finally {
    server.close();
  }
});
