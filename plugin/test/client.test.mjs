import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync(new URL('../client.js', import.meta.url), 'utf8');

function harness() {
  class FakeWindow extends EventTarget {
    constructor() {
      super();
      this.__ModuleLoader__ = {
        loaded: null,
        load(definition) { this.loaded = definition; },
      };
    }
  }
  class FakeDocument extends EventTarget {
    constructor() { super(); this.visibilityState = 'visible'; }
  }
  const window = new FakeWindow();
  const document = new FakeDocument();
  let timers = [];
  let nextId = 1;
  const calls = [];
  const context = {
    window,
    document,
    Event,
    Promise,
    console: { debug() {}, info() {}, warn() {}, error() {} },
    setTimeout(fn, delay) { const id = nextId++; timers.push({ id, fn, delay }); return id; },
    clearTimeout(id) { timers = timers.filter((timer) => timer.id !== id); },
  };
  vm.runInNewContext(source, context, { filename: 'plugin/client.js' });
  const definition = window.__ModuleLoader__.loaded;
  assert.ok(definition, 'client module registers with ModuleLoader');
  assert.equal(definition.id, '@local/dsh-github-trending-daily');
  const plugin = definition.factory();
  let cleanup = null;
  const ctx = {
    connection: { rpc: { call(...args) { calls.push(args); return Promise.resolve({ ok: true }); } } },
    effect(fn) { const dispose = fn(); assert.equal(typeof dispose, 'function'); cleanup = dispose; },
  };
  plugin.apply(ctx);
  return {
    window, document, calls, ctx,
    pendingTimers: () => timers.map((timer) => timer.delay),
    flushTimers() { const pending = timers; timers = []; pending.forEach((timer) => timer.fn()); },
    dispose() { cleanup(); },
  };
}

test('registers only the connection dependency and installs listeners via ctx.effect', () => {
  const h = harness();
  h.window.dispatchEvent(new Event('focus'));
  assert.deepEqual(h.pendingTimers(), [650], 'debounced instead of calling on every raw event');
  h.dispose();
});

test('focus and visibility during one reactivation collapse into a single trigger', () => {
  const h = harness();
  h.window.dispatchEvent(new Event('focus'));
  h.document.visibilityState = 'visible';
  h.document.dispatchEvent(new Event('visibilitychange'));
  assert.equal(h.pendingTimers().length, 1);
  h.flushTimers();
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0][0], '/github-trending-daily');
  assert.equal(h.calls[0][1], 'trigger');
  assert.equal(h.calls[0][2].reason, 'window-active');
  assert.equal(Object.keys(h.calls[0][2]).length, 1, 'only the reason is sent');
  assert.equal(h.calls[0].length, 3, 'no local token/port argument is involved');
});

test('visibility, online and persisted pageshow map to their own reasons', () => {
  const h = harness();
  h.document.dispatchEvent(new Event('visibilitychange'));
  h.flushTimers();
  assert.equal(h.calls.at(-1)[2].reason, 'window-visible');
  h.window.dispatchEvent(new Event('online'));
  h.flushTimers();
  assert.equal(h.calls.at(-1)[2].reason, 'network-online');
  const restored = new Event('pageshow');
  Object.defineProperty(restored, 'persisted', { value: true });
  h.window.dispatchEvent(restored);
  h.flushTimers();
  assert.equal(h.calls.at(-1)[2].reason, 'window-visible');
  const normal = new Event('pageshow');
  h.window.dispatchEvent(normal);
  assert.equal(h.pendingTimers().length, 0, 'ordinary pageshow is ignored');
  h.dispose();
});

test('host RPC failures are swallowed without unhandled rejections', async () => {
  const h = harness();
  const seen = [];
  h.ctx.connection.rpc.call = () => Promise.reject(new Error('host offline'));
  const unhandled = [];
  const listener = (reason) => unhandled.push(reason);
  process.once('unhandledRejection', listener);
  h.window.dispatchEvent(new Event('focus'));
  h.flushTimers();
  await new Promise((resolve) => setImmediate(resolve));
  process.removeListener('unhandledRejection', listener);
  assert.equal(unhandled.length, 0);
  h.dispose();
});

test('dispose removes every listener and pending timer', () => {
  const h = harness();
  h.window.dispatchEvent(new Event('focus'));
  h.dispose();
  assert.equal(h.pendingTimers().length, 0);
  h.window.dispatchEvent(new Event('focus'));
  h.document.dispatchEvent(new Event('visibilitychange'));
  h.window.dispatchEvent(new Event('online'));
  h.flushTimers();
  assert.equal(h.calls.length, 0);
});
