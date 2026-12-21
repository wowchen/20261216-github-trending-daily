import test from 'node:test';
import assert from 'node:assert/strict';
import { createChannelRoute, registerHostChannel } from '../rpc.js';

const CHANNEL = '/github-trending-daily';

function fakeWebServer() {
  const routes = [];
  return {
    routes,
    register(route) {
      routes.push(route);
      return () => {
        const index = routes.indexOf(route);
        if (index >= 0) routes.splice(index, 1);
      };
    },
  };
}

function fakeContext(connection, webServer) {
  return {
    get(name) {
      if (name === 'connection') return connection;
      if (name === 'webServer') return webServer;
      return undefined;
    },
    effect(factory) {
      const dispose = factory();
      return () => dispose?.();
    },
  };
}

function fakeRequest({ url = `${CHANNEL}/status`, method = 'POST', body = '', headers = {} } = {}) {
  return {
    url,
    method,
    headers: { 'content-type': 'application/json', ...headers },
    async *[Symbol.asyncIterator]() {
      if (body) yield Buffer.from(body);
    },
  };
}

function fakeResponse() {
  const out = { status: null, headers: null, body: '' };
  return {
    out,
    writeHead(status, headers) {
      out.status = status;
      out.headers = headers;
    },
    end(payload) {
      out.body = payload ?? '';
    },
  };
}

function envelope(endpoint, payload, rpcId = 'rpc-1') {
  return JSON.stringify({ type: 'client-request', rpcId, method: endpoint, payload });
}

test('mounts the channel on the Connection RPC registry when available', () => {
  const calls = [];
  let disposed = 0;
  const connection = {
    rpc: {
      handle(channel, handler) {
        calls.push({ channel, handler });
        return () => { disposed += 1; };
      },
    },
  };
  const webServer = fakeWebServer();
  const registration = registerHostChannel(fakeContext(connection, webServer), CHANNEL, () => ({ ok: true }));
  assert.equal(registration.mode, 'connection-rpc');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].channel, CHANNEL);
  assert.deepEqual(webServer.routes, []);
  registration.dispose();
  registration.dispose();
  assert.equal(disposed, 1, 'dispose is idempotent');
});

test('falls back to the WebServer channel when the registry rejects it', () => {
  const warnings = [];
  const connection = {
    rpc: {
      handle() {
        throw new Error('connection: RPC channels require a WebServer');
      },
    },
  };
  const webServer = fakeWebServer();
  const handler = async (endpoint, payload) => {
    if (endpoint === 'status') return { ok: true, value: { today: '2026-12-21', payload } };
    return { ok: false, error: { code: 'github-trending-daily/unknown-endpoint', message: `unknown endpoint: ${endpoint}`, details: {} } };
  };
  const registration = registerHostChannel(
    fakeContext(connection, webServer),
    CHANNEL,
    handler,
    { logger: { warn: (message) => warnings.push(message) } },
  );
  assert.equal(registration.mode, 'webserver-routes');
  assert.equal(webServer.routes.length, 1);
  assert.equal(warnings.length, 1);
  assert.match(warnings[0], /RPC channels require a WebServer/);
  const [route] = webServer.routes;
  assert.equal(route.kind, 'prefix');
  assert.equal(route.path, CHANNEL);
  assert.equal(route.auth, 'required');

  const ok = fakeResponse();
  return route.handler(
    fakeRequest({ url: `${CHANNEL}/status`, body: envelope('status', { reason: 'window-active' }) }),
    ok,
    { principal: { kind: 'owner' } },
  ).then(() => {
    const parsed = JSON.parse(ok.out.body);
    assert.equal(ok.out.status, 200);
    assert.equal(parsed.type, 'server-response');
    assert.equal(parsed.rpcId, 'rpc-1');
    assert.deepEqual(parsed.result.value, { today: '2026-12-21', payload: { reason: 'window-active' } });
    assert.equal(ok.out.headers['cache-control'], 'no-store');
    registration.dispose();
    assert.deepEqual(webServer.routes, []);
  });
});

test('fallback channel rejects malformed requests without touching the handler', async () => {
  const connection = { rpc: { handle() { throw new Error('no web server'); } } };
  const webServer = fakeWebServer();
  let called = 0;
  registerHostChannel(fakeContext(connection, webServer), CHANNEL, () => {
    called += 1;
    return { ok: true, value: null };
  });
  const [route] = webServer.routes;
  const peer = { principal: { kind: 'owner' } };

  const outsideChannel = fakeResponse();
  await route.handler(fakeRequest({ url: '/api/other' }), outsideChannel, peer);
  assert.equal(outsideChannel.out.status, 404);
  assert.equal(called, 0);

  const brokenPath = fakeResponse();
  await route.handler(fakeRequest({ url: `${CHANNEL}/../escape` }), brokenPath, peer);
  assert.equal(brokenPath.out.status, 404);
  assert.equal(called, 0);

  const wrongMethod = fakeResponse();
  await route.handler(fakeRequest({ method: 'GET' }), wrongMethod, peer);
  assert.equal(wrongMethod.out.status, 405);
  assert.equal(wrongMethod.out.headers.allow, 'POST');
  assert.equal(called, 0);

  const wrongType = fakeResponse();
  await route.handler(fakeRequest({ headers: { 'content-type': 'text/plain' } }), wrongType, peer);
  assert.equal(wrongType.out.status, 415);
  assert.equal(called, 0);

  const anonymous = fakeResponse();
  await route.handler(fakeRequest(), anonymous, undefined);
  assert.equal(anonymous.out.status, 401);
  assert.equal(called, 0);

  const brokenEnvelope = fakeResponse();
  await route.handler(fakeRequest({ body: '{"type":"client-request"}' }), brokenEnvelope, peer);
  assert.equal(brokenEnvelope.out.status, 400);
  assert.equal(called, 0);

  const unknownEndpoint = fakeResponse();
  await route.handler(fakeRequest({ url: `${CHANNEL}/unknown`, body: envelope('unknown', {}) }), unknownEndpoint, peer);
  assert.equal(unknownEndpoint.out.status, 200);
  assert.equal(JSON.parse(unknownEndpoint.out.body).result.ok, true);
  assert.equal(called, 1);
});

test('createChannelRoute returns an endpoint failure envelope when the handler throws', async () => {
  const route = createChannelRoute(CHANNEL, async () => {
    throw new Error('boom');
  });
  const response = fakeResponse();
  await route.handler(
    fakeRequest({ url: `${CHANNEL}/status`, body: envelope('status', {}, 'rpc-9') }),
    response,
    { principal: { kind: 'owner' } },
  );
  const parsed = JSON.parse(response.out.body);
  assert.equal(response.out.status, 200);
  assert.equal(parsed.rpcId, 'rpc-9');
  assert.equal(parsed.result.ok, false);
  assert.equal(parsed.result.error.code, 'github-trending-daily/internal');
});

test('registerHostChannel throws when neither carrier is available', () => {
  assert.throws(
    () => registerHostChannel(fakeContext(undefined, undefined), CHANNEL, () => ({ ok: true })),
    /no WebServer carrier/,
  );
});
