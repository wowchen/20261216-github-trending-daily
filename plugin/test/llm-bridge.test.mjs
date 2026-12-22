import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createLlmBridge, convertMessages } from '../llm-bridge.js';

function fakeContext({ provider = 'workbuddy', model = 'deepseek-v4.1-flash', stream } = {}) {
  const selection = { provider, model };
  const calls = [];
  const ctx = {
    get(name) {
      if (name === 'agentDefaultModel') {
        return { currentSelection: () => ({ ...selection }) };
      }
      if (name === 'llm') {
        return {
          stream(options) {
            calls.push(options);
            if (!stream) throw new Error('stream fake not installed');
            return stream(options, calls.length);
          },
        };
      }
      return undefined;
    },
  };
  return { ctx, selection, calls };
}

async function* textChunks(text) {
  yield { type: 'block-start', index: 0, blockType: 'text' };
  yield { type: 'reasoning-delta', index: 1, text: 'hidden chain of thought' };
  const half = Math.ceil(text.length / 2);
  yield { type: 'text-delta', index: 0, text: text.slice(0, half) };
  yield { type: 'text-delta', index: 0, text: text.slice(half) };
  yield { type: 'block-end', index: 0, block: { type: 'text', text } };
  yield { type: 'finish', reason: { kind: 'stop' } };
}

function authHeaders(info) {
  return { 'content-type': 'application/json', authorization: `Bearer ${info.apiKey}` };
}

async function startBridge(t, ctx, extra = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'dsh-llm-bridge-'));
  const statePath = path.join(dir, 'intro-llm-bridge.json');
  const bridge = createLlmBridge(ctx, { statePath, timeoutMs: 5000, ...extra });
  const info = await bridge.start();
  t.after(async () => {
    await bridge.close();
    fs.rmSync(dir, { recursive: true, force: true });
  });
  return { info, bridge, statePath };
}

test('convertMessages maps system prompts and user/assistant text blocks', () => {
  const converted = convertMessages([
    { role: 'system', content: '你是中文编辑' },
    { role: 'user', content: '请介绍项目' },
    { role: 'assistant', content: [{ type: 'text', text: '答案' }] },
    { role: 'tool', content: 'ignored role' },
    { role: 'user', content: [{ type: 'text', text: '补充' }] },
  ]);
  assert.equal(converted.system, '你是中文编辑');
  assert.deepEqual(converted.messages[0], { role: 'user', content: [{ type: 'text', text: '请介绍项目' }] });
  assert.deepEqual(converted.messages[1], { role: 'user', content: [{ type: 'text', text: '答案' }] });
  assert.deepEqual(converted.messages[2], { role: 'user', content: [{ type: 'text', text: '补充' }] });
  assert.equal(converted.messages.length, 3);
});

test('starts on loopback, writes a private descriptor, authenticates, and removes the descriptor on close', async (t) => {
  const { ctx } = fakeContext();
  const { info, bridge, statePath } = await startBridge(t, ctx);
  assert.match(info.baseUrl, /^http:\/\/127\.0\.0\.1:\d+\/v1$/);
  assert.equal(info.provider, 'workbuddy');
  assert.equal(info.model, 'deepseek-v4.1-flash');
  const descriptor = JSON.parse(fs.readFileSync(statePath, 'utf8'));
  assert.equal(descriptor.baseUrl, info.baseUrl);
  assert.equal(descriptor.apiKey, info.apiKey);
  assert.ok(info.apiKey.length >= 32);

  const denied = await fetch(`${info.baseUrl}/healthz`);
  assert.equal(denied.status, 401);
  const wrong = await fetch(`${info.baseUrl}/healthz`, { headers: { authorization: 'Bearer nope' } });
  assert.equal(wrong.status, 401);

  const health = await fetch(`${info.baseUrl}/healthz`, { headers: authHeaders(info) });
  assert.equal(health.status, 200);
  assert.deepEqual(await health.json(), { ok: true, service: 'dsh-github-trending-daily', provider: 'workbuddy', model: 'deepseek-v4.1-flash' });

  const models = await fetch(`${info.baseUrl}/models`, { headers: authHeaders(info) });
  const list = await models.json();
  assert.equal(list.data[0].id, 'workbuddy/deepseek-v4.1-flash');
  assert.equal(list.data[0].owned_by, 'workbuddy');

  const missing = await fetch(`${info.baseUrl}/unknown`, { headers: authHeaders(info) });
  assert.equal(missing.status, 404);

  await bridge.close();
  assert.equal(fs.existsSync(statePath), false);
  await assert.rejects(() => fetch(`${info.baseUrl}/healthz`, { headers: authHeaders(info) }));
});

test('chat completions streams through DSH llm with the active provider/model and reasoning off', async (t) => {
  const seen = [];
  const stream = async function* (options) {
    seen.push(options);
    yield* textChunks('这是一个把笔记整理成网页的小工具，适合不熟悉编程的人使用。');
  };
  const { ctx, selection } = fakeContext({ stream });
  const { info } = await startBridge(t, ctx);

  const response = await fetch(`${info.baseUrl}/chat/completions`, {
    method: 'POST',
    headers: authHeaders(info),
    body: JSON.stringify({
      model: 'ignored-by-bridge',
      messages: [
        { role: 'system', content: '你是科普编辑' },
        { role: 'user', content: '介绍 demo/app' },
      ],
      temperature: 0.25,
      max_tokens: 600,
    }),
  });
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.object, 'chat.completion');
  assert.equal(body.model, 'workbuddy/deepseek-v4.1-flash');
  assert.equal(body.choices[0].message.role, 'assistant');
  assert.equal(body.choices[0].message.content, '这是一个把笔记整理成网页的小工具，适合不熟悉编程的人使用。');
  assert.equal(body.choices[0].finish_reason, 'stop');
  assert.equal(seen.length, 1);
  assert.equal(seen[0].provider, 'workbuddy');
  assert.equal(seen[0].model, 'deepseek-v4.1-flash');
  assert.equal(seen[0].reasoningEffort, 'off');
  assert.equal(seen[0].maxTokens, 600);
  assert.equal(seen[0].temperature, 0.25);
  assert.equal(seen[0].system, '你是科普编辑');
  assert.deepEqual(seen[0].messages, [{ role: 'user', content: [{ type: 'text', text: '介绍 demo/app' }] }]);
  assert.ok(seen[0].signal instanceof AbortSignal);

  // Switching the active model in DSH is picked up on the next request without restarting the bridge.
  selection.provider = 'volcengine';
  selection.model = 'glm-5-3-flash-260828';
  const second = await fetch(`${info.baseUrl}/chat/completions`, {
    method: 'POST',
    headers: authHeaders(info),
    body: JSON.stringify({ messages: [{ role: 'user', content: '再来一次' }], max_tokens: 100000 }),
  });
  assert.equal(second.status, 200);
  const secondBody = await second.json();
  assert.equal(secondBody.model, 'volcengine/glm-5-3-flash-260828');
  assert.equal(seen[1].provider, 'volcengine');
  assert.equal(seen[1].model, 'glm-5-3-flash-260828');
  assert.equal(seen[1].reasoningEffort, 'off');
  assert.equal(seen[1].maxTokens, 4096, 'max_tokens is bounded');
});

test('retries once without forced reasoning effort when the active model cannot disable thinking', async (t) => {
  const seen = [];
  const stream = async function* (options) {
    seen.push(options);
    if (seen.length === 1) {
      throw Object.assign(new Error('does not support reasoning effort "off"'), { code: 'UNSUPPORTED_REASONING_EFFORT' });
    }
    yield* textChunks('这是一个足够长的中文介绍，用于验证第二种请求方式。');
  };
  const { ctx } = fakeContext({ provider: 'volcengine', model: 'think-only-model', stream });
  const { info } = await startBridge(t, ctx);
  const response = await fetch(`${info.baseUrl}/chat/completions`, {
    method: 'POST',
    headers: authHeaders(info),
    body: JSON.stringify({ messages: [{ role: 'user', content: '介绍项目' }] }),
  });
  assert.equal(response.status, 200);
  assert.equal((await response.json()).choices[0].message.content, '这是一个足够长的中文介绍，用于验证第二种请求方式。');
  assert.equal(seen.length, 2);
  assert.equal(seen[0].reasoningEffort, 'off');
  assert.equal('reasoningEffort' in seen[1], false);
});

test('returns an OpenAI-style error and does not retry other failures', async (t) => {
  let calls = 0;
  const stream = async function* () {
    calls += 1;
    yield { type: 'finish', reason: { kind: 'error', failure: { code: 'RATE_LIMITED', message: 'too many requests' } } };
  };
  const { ctx } = fakeContext({ stream });
  const { info } = await startBridge(t, ctx);

  const bad = await fetch(`${info.baseUrl}/chat/completions`, {
    method: 'POST',
    headers: authHeaders(info),
    body: JSON.stringify({ messages: [{ role: 'user', content: 'hi' }] }),
  });
  assert.equal(bad.status, 422);
  const errorBody = await bad.json();
  assert.equal(errorBody.error.code, 'RATE_LIMITED');
  assert.match(errorBody.error.message, /too many requests/);
  assert.equal(calls, 1);
});

test('returns 422 when DSH has no active model selected', async (t) => {
  const ctx = {
    get(name) {
      if (name === 'agentDefaultModel') return { currentSelection: () => null };
      if (name === 'llm') return { stream() { throw new Error('must not be called'); } };
      return undefined;
    },
  };
  const { info } = await startBridge(t, ctx);
  const response = await fetch(`${info.baseUrl}/chat/completions`, {
    method: 'POST',
    headers: authHeaders(info),
    body: JSON.stringify({ messages: [{ role: 'user', content: 'hi' }] }),
  });
  assert.equal(response.status, 422);
  assert.equal((await response.json()).error.code, 'no_active_model');
});
