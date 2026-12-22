/**
 * Loopback OpenAI-compatible bridge that lets the Python introduction pipeline
 * translate with the LLM the user is actually running in DSH.
 *
 * The bridge asks DSH's `agentDefaultModel` for the current selection on every
 * request and streams through DSH's `llm` service, so it inherits the active
 * provider (for example the WorkBuddy plugin), its login and its live model
 * choice. Only loopback clients holding the per-process bearer token can call it.
 */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { randomBytes, randomUUID, timingSafeEqual, createHash } from 'node:crypto';

const MAX_BODY_BYTES = 1 << 20;
const DEFAULT_TIMEOUT_MS = 90_000;

function writeJson(res, status, body, extraHeaders = {}) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(payload),
    'cache-control': 'no-store',
    ...extraHeaders,
  });
  res.end(payload);
}

function openAiError(res, status, code, message) {
  writeJson(res, status, { error: { code, message, type: 'bridge_error' } });
}

function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > limit) {
        const error = new Error('request body too large');
        error.statusCode = 413;
        error.code = 'request_too_large';
        reject(error);
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

function tokenMatches(header, expected) {
  if (typeof header !== 'string') return false;
  const match = /^Bearer\s+(.+)$/i.exec(header.trim());
  if (!match) return false;
  const a = createHash('sha256').update(match[1]).digest();
  const b = createHash('sha256').update(expected).digest();
  return timingSafeEqual(a, b);
}

function contentText(content) {
  if (typeof content === 'string') return content;
  if (Array.isArray(content)) {
    return content.map((part) => (typeof part === 'string' ? part : String(part?.text ?? ''))).join('');
  }
  if (content && typeof content === 'object') return String(content.text ?? '');
  return '';
}

/** Convert an OpenAI chat-completions body to DSH GenerateOptions pieces. */
export function convertMessages(rawMessages) {
  const systems = [];
  const messages = [];
  for (const item of Array.isArray(rawMessages) ? rawMessages : []) {
    if (!item || typeof item !== 'object') continue;
    const role = String(item.role || 'user').toLowerCase();
    const text = contentText(item.content);
    if (!text) continue;
    if (role === 'system' || role === 'developer') {
      systems.push(text);
      continue;
    }
    if (role !== 'user' && role !== 'assistant') continue;
    messages.push({ role: 'user', content: [{ type: 'text', text }] });
  }
  return { system: systems.join('\n\n'), messages };
}

async function collectText(llm, options) {
  const deltas = new Map();
  const finals = new Map();
  let finish = null;
  for await (const chunk of llm.stream(options)) {
    if (!chunk || typeof chunk !== 'object') continue;
    if (chunk.type === 'text-delta') {
      deltas.set(chunk.index ?? 0, (deltas.get(chunk.index ?? 0) || '') + String(chunk.text ?? ''));
    } else if (chunk.type === 'block-end' && chunk.block?.type === 'text') {
      finals.set(chunk.index ?? 0, String(chunk.block.text ?? ''));
    } else if (chunk.type === 'finish') {
      finish = chunk.reason || null;
    }
  }
  if (finish && finish.kind === 'error') {
    const failure = finish.failure || {};
    const error = new Error(failure.message || 'DSH model request failed');
    error.code = failure.code || 'LLM_ERROR';
    error.status = failure.status;
    throw error;
  }
  if (finish && finish.kind === 'aborted') {
    const failure = finish.failure || {};
    const error = new Error(failure.message || 'DSH model request aborted');
    error.code = 'ABORTED';
    throw error;
  }
  const ordered = [...deltas.keys()].sort((a, b) => a - b);
  let text = ordered.map((key) => deltas.get(key)).join('');
  if (!text.trim() && finals.size > 0) {
    text = [...finals.keys()].sort((a, b) => a - b).map((key) => finals.get(key)).join('');
  }
  text = text.trim();
  if (!text) throw Object.assign(new Error('DSH model returned empty text'), { code: 'EMPTY_RESPONSE' });
  return text;
}

/**
 * Start the loopback model bridge.
 * @param ctx - Host plugin context (reads `agentDefaultModel`, `llm` live).
 * @param options - `{ statePath?, logger?, timeoutMs?, name? }`.
 * @returns `{ start, close, info, url }`.
 */
export function createLlmBridge(ctx, options = {}) {
  const logger = options.logger || {};
  const statePath = options.statePath ? path.resolve(options.statePath) : null;
  const timeoutMs = Math.max(1000, Number(options.timeoutMs) || DEFAULT_TIMEOUT_MS);
  const name = options.name || 'dsh-github-trending-daily';
  const token = randomBytes(32).toString('base64url');
  let server = null;
  let startPromise = null;
  let listening = false;
  let closed = false;
  let currentInfo = null;

  function currentSelection() {
    const service = typeof ctx?.get === 'function' ? ctx.get('agentDefaultModel') : undefined;
    const selection = service?.currentSelection?.();
    if (!selection || typeof selection.provider !== 'string' || typeof selection.model !== 'string' || !selection.provider || !selection.model) {
      const error = new Error('DSH has no active default model selected');
      error.statusCode = 422;
      error.code = 'no_active_model';
      throw error;
    }
    return { provider: selection.provider, model: selection.model };
  }

  function modelLabel(selection) {
    return `${selection.provider}/${selection.model}`;
  }

  async function generate(body) {
    const llm = typeof ctx?.get === 'function' ? ctx.get('llm') : undefined;
    if (!llm || typeof llm.stream !== 'function') {
      const error = new Error('DSH llm service is unavailable');
      error.statusCode = 503;
      error.code = 'llm_unavailable';
      throw error;
    }
    const selection = currentSelection();
    const { system, messages } = convertMessages(body.messages);
    if (messages.length === 0) {
      const error = new Error('messages must contain at least one user message');
      error.statusCode = 422;
      error.code = 'invalid_messages';
      throw error;
    }
    const rawMax = Number(body.max_tokens);
    const maxTokens = Number.isFinite(rawMax) ? Math.max(32, Math.min(4096, Math.round(rawMax))) : 800;
    const temperature = Number(body.temperature);
    const base = { provider: selection.provider, model: selection.model, messages, maxTokens };
    if (system) base.system = system;
    if (Number.isFinite(temperature)) base.temperature = temperature;
    const attempts = [{ ...base, reasoningEffort: 'off' }, base];
    let lastError = null;
    for (let attempt = 0; attempt < attempts.length; attempt += 1) {
      const signal = AbortSignal.timeout(timeoutMs);
      try {
        const text = await collectText(llm, { ...attempts[attempt], signal });
        return { text, selection };
      } catch (error) {
        lastError = error;
        // Models that cannot disable reasoning reject `off`; retry once with adapter defaults.
        if (attempt === 0 && error && error.code === 'UNSUPPORTED_REASONING_EFFORT') continue;
        throw error;
      }
    }
    throw lastError || new Error('DSH model request failed');
  }

  async function handle(req, res) {
    try {
      const url = new URL(req.url || '/', 'http://127.0.0.1');
      if (!tokenMatches(req.headers.authorization, token)) {
        openAiError(res, 401, 'unauthorized', 'missing or invalid bridge bearer token');
        return;
      }
      if (req.method === 'GET' && url.pathname === '/v1/healthz') {
        let selection = null;
        try {
          selection = currentSelection();
        } catch {
          selection = null;
        }
        writeJson(res, 200, { ok: true, service: name, ...(selection || {}) });
        return;
      }
      if (req.method === 'GET' && (url.pathname === '/v1/models' || url.pathname === '/v1/models/')) {
        let selection = null;
        try {
          selection = currentSelection();
        } catch {
          selection = null;
        }
        writeJson(res, 200, {
          object: 'list',
          data: selection ? [{ id: modelLabel(selection), object: 'model', created: 0, owned_by: selection.provider }] : [],
        });
        return;
      }
      if (req.method === 'POST' && (url.pathname === '/v1/chat/completions' || url.pathname === '/v1/chat/completions/')) {
        let body;
        try {
          body = JSON.parse(await readBody(req, MAX_BODY_BYTES));
        } catch (error) {
          openAiError(res, error && error.statusCode ? error.statusCode : 400, (error && error.code) || 'invalid_json', 'request body must be JSON');
          return;
        }
        if (!body || typeof body !== 'object') {
          openAiError(res, 422, 'invalid_request', 'request body must be an object');
          return;
        }
        try {
          const { text, selection } = await generate(body);
          writeJson(res, 200, {
            id: `chatcmpl-${randomUUID()}`,
            object: 'chat.completion',
            created: Math.floor(Date.now() / 1000),
            model: modelLabel(selection),
            choices: [{ index: 0, message: { role: 'assistant', content: text }, finish_reason: 'stop' }],
            usage: { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
          });
        } catch (error) {
          const status = error && error.statusCode ? error.statusCode : 422;
          openAiError(res, status, (error && error.code) || 'model_error', String((error && error.message) || error));
        }
        return;
      }
      openAiError(res, 404, 'not_found', `no such bridge route: ${req.method} ${url.pathname}`);
    } catch (error) {
      if (!res.headersSent) openAiError(res, 500, 'bridge_internal', String((error && error.message) || error));
      else res.end();
    }
  }

  function persistDescriptor() {
    if (!statePath) return;
    let selection = null;
    try {
      selection = currentSelection();
    } catch {
      selection = null;
    }
    currentInfo = {
      schemaVersion: 1,
      baseUrl: `http://127.0.0.1:${server.address().port}/v1`,
      apiKey: token,
      provider: selection?.provider || null,
      model: selection?.model || null,
      pid: process.pid,
      startedAt: new Date().toISOString(),
    };
    try {
      fs.mkdirSync(path.dirname(statePath), { recursive: true });
      const temporary = `${statePath}.${process.pid}.tmp`;
      fs.writeFileSync(temporary, `${JSON.stringify(currentInfo, null, 2)}\n`, 'utf8');
      fs.renameSync(temporary, statePath);
    } catch (error) {
      logger.warn?.(`cannot write LLM bridge descriptor: ${(error && error.message) || error}`);
    }
  }

  function start() {
    if (startPromise) return startPromise;
    startPromise = new Promise((resolve, reject) => {
      server = http.createServer((req, res) => {
        handle(req, res).catch((error) => {
          if (!res.headersSent) openAiError(res, 500, 'bridge_internal', String((error && error.message) || error));
        });
      });
      server.once('error', (error) => {
        listening = false;
        reject(error);
      });
      server.listen(0, '127.0.0.1', () => {
        listening = true;
        persistDescriptor();
        logger.info?.(`LLM bridge ready at ${currentInfo?.baseUrl} (${currentInfo?.provider || 'no provider'}/${currentInfo?.model || 'no model'})`);
        resolve(currentInfo);
      });
    });
    return startPromise;
  }

  async function close() {
    closed = true;
    if (!server) return;
    if (listening) {
      await new Promise((resolve) => {
        server.close(() => resolve());
        // Keep-alive sockets from the Python child can delay close; they end with the sync.
        if (typeof server.closeAllConnections === 'function') server.closeAllConnections();
      });
    }
    listening = false;
    if (statePath) {
      try {
        const doc = JSON.parse(fs.readFileSync(statePath, 'utf8'));
        if (doc && doc.apiKey === token) fs.unlinkSync(statePath);
      } catch {
        /* descriptor already gone or not ours */
      }
    }
  }

  return {
    start,
    close,
    info: () => currentInfo,
    url: () => (server && listening ? `http://127.0.0.1:${server.address().port}/v1` : null),
    get closed() {
      return closed;
    },
  };
}
