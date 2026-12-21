/**
 * Host-side registration of the Client trigger channel, with a WebServer fallback.
 *
 * The browser half calls `ctx.connection.rpc.call('/github-trending-daily', …)`.
 * On DSH 0.3.0-rc.3 the Host registers that channel through
 * `connection.rpc.handle()`. On 0.3.0-rc.4 the Connection service mounts RPC
 * channels on a WebServer it cannot see from its own service context, so the
 * call throws `connection: RPC channels require a WebServer` and takes the
 * whole plugin fiber down before the lifecycle sync ever runs. The failing
 * call registers nothing, so when it is rejected we mount the identical
 * channel directly on `ctx.webServer`: same path, same JSON envelope, same
 * `auth: 'required'`, which keeps the browser half unchanged.
 */
const ENDPOINT_SEGMENT = /^[A-Za-z0-9_$.-]+$/;
/** This channel only carries small JSON payloads (trigger reasons and status summaries). */
const MAX_BODY_BYTES = 1 << 20;

function once(dispose) {
  let disposed = false;
  return () => {
    if (disposed) return;
    disposed = true;
    try {
      dispose?.();
    } catch {
      /* the carrier may already be gone while the profile unloads */
    }
  };
}

function sendJson(res, status, body, extraHeaders = {}) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(payload),
    'cache-control': 'no-store',
    ...extraHeaders,
  });
  res.end(payload);
}

function errorResult(rpcId, code, message) {
  return { type: 'server-response', rpcId, result: { ok: false, error: { code, message, details: {} } } };
}

async function readBody(req, limit) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > limit) {
      const error = new Error('request body too large');
      error.status = 413;
      throw error;
    }
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString('utf8');
}

function endpointFromPath(pathname, channel) {
  if (!pathname.startsWith(`${channel}/`)) return null;
  const endpoint = pathname.slice(channel.length + 1);
  if (endpoint.split('/').some((segment) => segment === '' || segment === '.' || segment === '..' || !ENDPOINT_SEGMENT.test(segment))) return null;
  return endpoint;
}

/**
 * Build the prefix route the Connection service would have registered.
 * @param channel - absolute logical channel such as `/github-trending-daily`.
 * @param handler - `(endpoint, payload, signal, peer) => result` endpoint dispatcher.
 * @returns one `webServer.register` route.
 */
export function createChannelRoute(channel, handler) {
  return {
    kind: 'prefix',
    path: channel,
    auth: 'required',
    async handler(req, res, peer) {
      if (peer === undefined || peer === null) {
        sendJson(res, 401, { error: 'unauthenticated' });
        return;
      }
      const url = new URL(req.url || '/', 'http://127.0.0.1');
      const endpoint = endpointFromPath(url.pathname, channel);
      if (endpoint === null) {
        sendJson(res, 404, { error: 'not found' });
        return;
      }
      if (String(req.method || '').toUpperCase() !== 'POST') {
        res.writeHead(405, { allow: 'POST', 'cache-control': 'no-store' });
        res.end();
        return;
      }
      const contentType = String(req.headers['content-type'] || '').split(';', 1)[0].trim().toLowerCase();
      if (contentType !== 'application/json') {
        sendJson(res, 415, { error: 'content type must be application/json' });
        return;
      }
      let text;
      try {
        text = await readBody(req, MAX_BODY_BYTES);
      } catch (error) {
        sendJson(res, error && error.status ? error.status : 400, { error: String((error && error.message) || error) });
        return;
      }
      let body;
      try {
        body = JSON.parse(text);
      } catch {
        sendJson(res, 400, { error: 'body is not JSON' });
        return;
      }
      if (!body || body.type !== 'client-request' || typeof body.rpcId !== 'string' || body.method !== endpoint) {
        sendJson(res, 400, { error: 'invalid client-request envelope' });
        return;
      }
      try {
        const result = await handler(endpoint, body.payload, undefined, peer);
        sendJson(res, 200, { type: 'server-response', rpcId: body.rpcId, result });
      } catch (error) {
        sendJson(res, 200, errorResult(body.rpcId, 'github-trending-daily/internal', String((error && error.message) || error)));
      }
    },
  };
}

/**
 * Register the Client trigger channel on whichever carrier this DSH version exposes.
 * @param ctx - the Host plugin context (injects `connection` and `webServer`).
 * @param channel - absolute logical channel.
 * @param handler - endpoint dispatcher.
 * @param options - optional logger; `warn(message)` records a carrier fallback.
 * @returns `{ mode, dispose }`; `mode` is `connection-rpc` or `webserver-routes`.
 * @throws when neither carrier can register the channel.
 */
export function registerHostChannel(ctx, channel, handler, options = {}) {
  const warn = (message) => {
    try {
      options.logger?.warn?.(message);
    } catch {
      /* logging must never decide whether sync works */
    }
  };
  const connection = ctx?.get ? ctx.get('connection') : ctx?.connection;
  const rpc = connection?.rpc;
  if (rpc && typeof rpc.handle === 'function') {
    try {
      return { mode: 'connection-rpc', dispose: once(rpc.handle(channel, handler)) };
    } catch (error) {
      warn(`connection RPC channel rejected: ${(error && error.message) || error}`);
    }
  } else {
    warn('connection RPC registry unavailable');
  }
  const webServer = ctx?.get ? ctx.get('webServer') : ctx?.webServer;
  if (!webServer || typeof webServer.register !== 'function') {
    throw new Error('no WebServer carrier for the client trigger channel');
  }
  const route = createChannelRoute(channel, handler);
  const dispose = ctx.effect(() => webServer.register(route), `github-trending-daily: ${channel} fallback channel`);
  return { mode: 'webserver-routes', dispose: once(dispose) };
}
