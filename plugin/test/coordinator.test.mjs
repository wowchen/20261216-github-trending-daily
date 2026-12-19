import test from 'node:test';
import assert from 'node:assert/strict';
import { SyncCoordinator } from '../coordinator.js';
import * as hostPlugin from '../index.js';

const tick = () => new Promise((resolve) => setImmediate(resolve));

test('host plugin waits for both the connection and WebServer services at startup', () => {
  assert.deepEqual([...hostPlugin.inject].sort(), ['connection', 'webServer']);
});

function deferredCoordinator(extra = {}) {
  let now = 1_000_000;
  const calls = [];
  const coordinator = new SyncCoordinator({
    now: () => now,
    ...extra,
    run: (reason) => new Promise((resolve, reject) => { calls.push({ reason, resolve, reject }); }),
  });
  return {
    coordinator,
    calls,
    advance(ms) { now += ms; },
    now: () => now,
  };
}

test('startup runs immediately; wake/manual arriving during a run collapse into one follow-up', async () => {
  const h = deferredCoordinator({ focusCooldownMs: 180_000 });
  assert.deepEqual(h.coordinator.trigger('startup'), { accepted: true, outcome: 'started', reason: 'startup' });
  assert.equal(h.calls.length, 1);
  assert.equal(h.coordinator.status().running, true);
  const queuedWake = h.coordinator.trigger('system-wake');
  assert.equal(queuedWake.outcome, 'queued');
  const queuedManual = h.coordinator.trigger('manual');
  assert.equal(queuedManual.outcome, 'queued');
  assert.equal(h.coordinator.status().pending, 'system-wake');
  assert.equal(h.calls.length, 1, 'no parallel run starts while one is active');
  h.calls[0].resolve({ ok: true, exitCode: 0 });
  await tick();
  assert.equal(h.calls.length, 2, 'exactly one follow-up starts');
  assert.equal(h.calls[1].reason, 'system-wake');
  assert.equal(h.coordinator.status().pending, null);
  h.calls[1].resolve({ ok: true, exitCode: 0 });
  await h.coordinator.whenIdle();
  assert.equal(h.calls.length, 2);
  assert.equal(h.coordinator.status().startedCount, 2);
  assert.equal(h.coordinator.status().last.ok, true);
});

test('focus, visibility and online triggers share cooldown and are coalesced while running', async () => {
  const h = deferredCoordinator({ focusCooldownMs: 180_000 });
  assert.equal(h.coordinator.trigger('window-active').outcome, 'started');
  const duringRun = h.coordinator.trigger('window-visible');
  assert.equal(duringRun.accepted, false);
  assert.equal(duringRun.outcome, 'coalesced');
  h.calls[0].resolve({ ok: true });
  await h.coordinator.whenIdle();
  const inCooldown = h.coordinator.trigger('window-visible');
  assert.equal(inCooldown.outcome, 'cooldown');
  assert.equal(inCooldown.accepted, false);
  assert.equal(inCooldown.retryAfterMs, 180_000);
  h.advance(179_999);
  assert.equal(h.coordinator.trigger('network-online').outcome, 'cooldown');
  h.advance(1);
  assert.equal(h.coordinator.trigger('network-online').outcome, 'started');
  h.calls[1].resolve({ ok: true });
  await h.coordinator.whenIdle();
  assert.deepEqual(h.calls.map((call) => call.reason), ['window-active', 'network-online']);
});

test('a focus event after startup is suppressed during the cooldown', async () => {
  const h = deferredCoordinator({ focusCooldownMs: 180_000 });
  h.coordinator.trigger('startup');
  h.calls[0].resolve({ ok: true });
  await h.coordinator.whenIdle();
  assert.equal(h.coordinator.trigger('window-active').outcome, 'cooldown');
  h.advance(180_000);
  assert.equal(h.coordinator.trigger('window-active').outcome, 'started');
  h.calls[1].resolve({ ok: true });
  await h.coordinator.whenIdle();
});

test('a failed run does not engage the focus/network cooldown: recovery triggers work immediately', async () => {
  const h = deferredCoordinator({ focusCooldownMs: 180_000 });
  h.coordinator.trigger('startup');
  h.calls[0].resolve({ ok: false, exitCode: 1 });
  await h.coordinator.whenIdle();
  assert.equal(h.coordinator.status().last.ok, false);
  h.advance(20_000);
  const online = h.coordinator.trigger('network-online');
  assert.equal(online.outcome, 'started', 'restored connectivity can retry right away');
  h.calls[1].resolve({ ok: true, exitCode: 0 });
  await h.coordinator.whenIdle();
  assert.equal(h.coordinator.status().lastSuccessAt, h.now());
  // Once a run has succeeded, normal focus cooldown applies again.
  assert.equal(h.coordinator.trigger('window-active').outcome, 'cooldown');
});

test('delay-race: startup arriving while a focus-triggered sync runs is coalesced, not queued', async () => {
  const h = deferredCoordinator({ focusCooldownMs: 180_000 });
  assert.equal(h.coordinator.trigger('window-active').outcome, 'started');
  const startup = h.coordinator.trigger('startup');
  assert.equal(startup.accepted, false);
  assert.equal(startup.outcome, 'coalesced');
  assert.equal(startup.detail, 'covered-by-active-sync');
  h.calls[0].resolve({ ok: true, exitCode: 0 });
  await h.coordinator.whenIdle();
  assert.deepEqual(h.calls.map((call) => call.reason), ['window-active'], 'only one sync for one activation');
  assert.equal(h.coordinator.status().startedCount, 1);
  assert.equal(h.coordinator.trigger('window-active').outcome, 'cooldown');
  const lateStartup = h.coordinator.trigger('startup');
  assert.equal(lateStartup.accepted, false);
  assert.equal(lateStartup.outcome, 'coalesced');
  assert.equal(lateStartup.detail, 'already-synced-since-activation');
  assert.equal(h.calls.length, 1, 'even a startup timer that fires after the early run does not duplicate it');
});

test('runner rejection is contained and later triggers still work', async () => {
  const errors = [];
  const h = deferredCoordinator({ logger: { error: (...args) => errors.push(args) } });
  h.coordinator.trigger('startup');
  h.calls[0].reject(new Error('boom'));
  await h.coordinator.whenIdle();
  assert.equal(h.coordinator.status().running, false);
  assert.equal(h.coordinator.status().last.ok, false);
  assert.match(h.coordinator.status().last.error, /boom/);
  assert.equal(errors.length, 1);
  assert.equal(h.coordinator.trigger('manual').outcome, 'started');
  h.calls[1].resolve({ ok: false, exitCode: 1 });
  await h.coordinator.whenIdle();
  assert.equal(h.coordinator.status().last.ok, false);
});

test('dispose drops queued work and refuses new triggers', async () => {
  const h = deferredCoordinator();
  h.coordinator.trigger('startup');
  h.coordinator.trigger('system-wake');
  h.coordinator.dispose();
  assert.equal(h.coordinator.status().pending, null);
  h.calls[0].resolve({ ok: true });
  await h.coordinator.whenIdle();
  assert.equal(h.calls.length, 1, 'pending follow-up was discarded');
  assert.equal(h.coordinator.trigger('manual').outcome, 'disposed');
});
