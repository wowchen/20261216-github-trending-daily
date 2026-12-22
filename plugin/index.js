/**
 * Host half of the GitHub Trending Daily DSH plugin.
 * - startup: trigger a background sync once when the Host plugin activates
 * - system wake: detect wall-clock vs monotonic drift after sleep
 * - window reactivation: Client half calls the `trigger` RPC
 * - single-flight queue with one coalesced follow-up
 * - spawns the same cross-platform Python automation used by manual CLI runs
 */
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { SyncCoordinator } from './coordinator.js';
import { registerHostChannel } from './rpc.js';
import { createLlmBridge } from './llm-bridge.js';

const PLUGIN_NAME = '@local/dsh-github-trending-daily';
const PLUGIN_VERSION = '1.0.2';
const CHANNEL = '/github-trending-daily';
const CLIENT_REASONS = new Set(['window-active', 'window-visible', 'network-online']);

const DEFAULTS = {
  repoPath: '',
  python: '',
  startupDelayMs: 900,
  wakeCheckIntervalMs: 30_000,
  wakeDriftThresholdMs: 15_000,
  focusCooldownMs: 180_000,
  runTimeoutMs: 900_000,
  killGraceMs: 5_000,
  logTailBytes: 16_384,
};

function logInfo(...args) { console.info('[github-trending-daily]', ...args); }
function logWarn(...args) { console.warn('[github-trending-daily]', ...args); }
function logError(...args) { console.error('[github-trending-daily]', ...args); }

function resolveOptions(config) {
  const input = config && typeof config === 'object' ? config : {};
  const resolved = { ...DEFAULTS };
  for (const key of Object.keys(DEFAULTS)) {
    if (input[key] !== undefined && input[key] !== null) resolved[key] = input[key];
  }
  resolved.startupDelayMs = Math.max(0, Number(resolved.startupDelayMs) || 0);
  resolved.wakeCheckIntervalMs = Math.max(1_000, Number(resolved.wakeCheckIntervalMs) || DEFAULTS.wakeCheckIntervalMs);
  resolved.wakeDriftThresholdMs = Math.max(1_000, Number(resolved.wakeDriftThresholdMs) || DEFAULTS.wakeDriftThresholdMs);
  resolved.focusCooldownMs = Math.max(0, Number(resolved.focusCooldownMs) || 0);
  resolved.runTimeoutMs = Math.max(10_000, Number(resolved.runTimeoutMs) || DEFAULTS.runTimeoutMs);
  resolved.killGraceMs = Math.max(100, Number(resolved.killGraceMs) || DEFAULTS.killGraceMs);
  return resolved;
}

function resolveRepoDir(options, moduleUrl) {
  const detected = path.resolve(path.dirname(fs.realpathSync(fileURLToPath(moduleUrl))), '..');
  const configured = typeof options.repoPath === 'string' ? options.repoPath.trim() : '';
  return configured ? path.resolve(detected, configured) : detected;
}

function resolvePython(options) {
  if (typeof options.python === 'string' && options.python.trim()) return options.python.trim();
  if (process.env.GITHUB_TRENDING_PYTHON) return process.env.GITHUB_TRENDING_PYTHON;
  if (process.platform === 'win32') return 'python';
  if (fs.existsSync('/usr/bin/python3')) return '/usr/bin/python3';
  return 'python3';
}

function buildEnv() {
  const env = { ...process.env, GIT_TERMINAL_PROMPT: '0', GIT_PAGER: 'cat', PYTHONUNBUFFERED: '1' };
  if (process.platform === 'darwin') {
    // DSH launched from Finder may not inherit the Homebrew PATH that holds git.
    const prefixes = ['/opt/homebrew/bin', '/usr/local/bin', '/usr/bin', '/bin', '/usr/sbin', '/sbin'];
    const existing = env.PATH ? env.PATH.split(':') : [];
    env.PATH = [...prefixes.filter((dir) => !existing.includes(dir)), ...existing].join(':');
  }
  return env;
}

function tailBytes(text, maxBytes) {
  if (!text) return '';
  return text.length <= maxBytes ? text : text.slice(text.length - maxBytes);
}

function atomicWriteJson(target, value) {
  fs.mkdirSync(path.dirname(target), { recursive: true });
  const temporary = `${target}.${process.pid}.${Date.now()}.tmp`;
  fs.writeFileSync(temporary, `${JSON.stringify(value, null, 2)}\n`, 'utf8');
  try {
    fs.renameSync(temporary, target);
  } catch (error) {
    try { fs.unlinkSync(target); } catch { /* absent */ }
    fs.renameSync(temporary, target);
  }
}

export const name = PLUGIN_NAME;
export const version = PLUGIN_VERSION;
// `ctx.connection.rpc.handle()` registers its channel on the WebServer. Wait
// for both services so a cold DSH start cannot evaluate `apply` before the
// server exists (which left the plugin fiber failed after a restart).
export const inject = ['connection', 'webServer'];

export function apply(ctx, config) {
  const options = resolveOptions(config);
  const repoDir = resolveRepoDir(options, import.meta.url);
  const runner = path.join(repoDir, 'automation', 'run.py');
  const python = resolvePython(options);
  const statusPath = path.join(repoDir, '.state', 'plugin-status.json');
  const env = buildEnv();
  // Loopback OpenAI-compatible endpoint backed by the DSH model the user is running.
  // The Python intro pipeline prefers it over any separately configured API key.
  const llmBridge = createLlmBridge(ctx, {
    statePath: path.join(repoDir, '.state', 'intro-llm-bridge.json'),
    logger: { info: logInfo, warn: logWarn, error: logError },
  });
  const bridgeReady = llmBridge.start().catch((error) => {
    logWarn('LLM bridge unavailable; intro generation falls back to configured providers:', error && error.message ? error.message : error);
    return null;
  });

  let disposed = false;
  let activeChild = null;
  let state = {
    schemaVersion: 1,
    plugin: { name: PLUGIN_NAME, version: PLUGIN_VERSION },
    repoDir,
    running: false,
    lastRun: null,
    lastSuccess: null,
    updatedAt: null,
  };
  try {
    const previous = JSON.parse(fs.readFileSync(statusPath, 'utf8'));
    if (previous && previous.lastSuccess) state.lastSuccess = previous.lastSuccess;
    if (previous && previous.lastRun) state.lastRun = previous.lastRun;
  } catch { /* first run or unreadable previous status */ }

  function persistState(patch) {
    state = { ...state, ...patch, updatedAt: new Date().toISOString() };
    try { atomicWriteJson(statusPath, state); } catch (error) { logWarn('cannot persist status file', error && error.message ? error.message : error); }
  }

  function stopChild(child, signal) {
    if (!child || child.exitCode !== null || child.signalCode !== null) return;
    try { child.kill(signal || 'SIGTERM'); } catch { /* already gone */ }
  }

  async function runTask(reason) {
    if (disposed) return { ok: false, aborted: true, exitCode: null, durationMs: 0, error: 'plugin disposed' };
    await bridgeReady;
    const startedMs = Date.now();
    const startedAt = new Date(startedMs).toISOString();
    persistState({ running: true, lastTrigger: reason, currentStartedAt: startedAt });
    const args = [runner, 'sync', '--repo', repoDir, '--trigger', reason, '--json'];
    logInfo(`starting sync (${reason}) → ${python} ${args.join(' ')}`);
    const outcome = await new Promise((resolve) => {
      let settled = false;
      let stdout = '';
      let stderr = '';
      let timedOut = false;
      let aborted = false;
      let timeoutTimer = null;
      let killTimer = null;
      let child;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        if (timeoutTimer) clearTimeout(timeoutTimer);
        if (killTimer) clearTimeout(killTimer);
        if (activeChild === child) activeChild = null;
        resolve(value);
      };
      try {
        child = spawn(python, args, { cwd: repoDir, env, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
      } catch (error) {
        finish({ ok: false, exitCode: null, durationMs: Date.now() - startedMs, error: String(error && error.message ? error.message : error) });
        return;
      }
      activeChild = child;
      const maxStdout = 2 * 1024 * 1024;
      child.stdout.setEncoding('utf8');
      child.stderr.setEncoding('utf8');
      child.stdout.on('data', (chunk) => {
        stdout += chunk;
        if (stdout.length > maxStdout) stdout = stdout.slice(stdout.length - maxStdout);
      });
      child.stderr.on('data', (chunk) => { stderr = tailBytes(stderr + chunk, options.logTailBytes); });
      child.on('error', (error) => {
        finish({ ok: false, exitCode: null, durationMs: Date.now() - startedMs, error: String(error && error.message ? error.message : error), stderrTail: stderr.trim() || null });
      });
      child.on('close', (code, signal) => {
        let result = null;
        let parseError = null;
        const trimmed = stdout.trim();
        if (trimmed) {
          try { result = JSON.parse(trimmed); } catch (error) { parseError = String(error && error.message ? error.message : error); }
        }
        const ok = !timedOut && !aborted && code === 0 && Boolean(result && result.ok === true);
        finish({
          ok,
          exitCode: code,
          signal: signal || null,
          timedOut,
          aborted,
          durationMs: Date.now() - startedMs,
          result,
          parseError,
          stderrTail: stderr.trim() ? tailBytes(stderr.trim(), 4000) : null,
        });
      });
      timeoutTimer = setTimeout(() => {
        timedOut = true;
        logWarn(`sync exceeded ${options.runTimeoutMs}ms; terminating child ${child.pid ?? ''}`);
        stopChild(child, 'SIGTERM');
        killTimer = setTimeout(() => stopChild(child, 'SIGKILL'), options.killGraceMs);
      }, options.runTimeoutMs);
    });
    if (disposed && outcome.exitCode !== 0) outcome.aborted = true;
    const finishedAt = new Date().toISOString();
    const lastRun = {
      trigger: reason,
      startedAt,
      finishedAt,
      durationMs: outcome.durationMs,
      ok: Boolean(outcome.ok),
      exitCode: outcome.exitCode ?? null,
      signal: outcome.signal || null,
      timedOut: Boolean(outcome.timedOut),
      aborted: Boolean(outcome.aborted),
      result: outcome.result || null,
      error: outcome.error || (outcome.parseError ? `invalid JSON output: ${outcome.parseError}` : null),
      stderrTail: outcome.stderrTail || null,
    };
    const patch = { running: false, currentStartedAt: null, lastRun };
    if (outcome.ok) {
      patch.lastSuccess = {
        at: finishedAt,
        trigger: reason,
        status: outcome.result?.status || null,
        today: outcome.result?.today || null,
        commit: Array.isArray(outcome.result?.commits) && outcome.result.commits.length ? outcome.result.commits[outcome.result.commits.length - 1] : null,
      };
    }
    persistState(patch);
    if (outcome.ok) logInfo(`sync done (${reason}) status=${outcome.result?.status} :: ${outcome.result?.message || ''}`);
    else logWarn(`sync failed (${reason}) exit=${outcome.exitCode} ${outcome.error || outcome.result?.message || outcome.result?.status || ''}`);
    return lastRun;
  }

  const coordinator = new SyncCoordinator({ run: runTask, focusCooldownMs: options.focusCooldownMs, logger: { error: logError } });
  const rpcHandler = async (endpoint, payload) => {
    try {
      if (endpoint === 'trigger') {
        const reason = payload && typeof payload === 'object' ? payload.reason : undefined;
        if (!CLIENT_REASONS.has(reason)) {
          return { ok: false, error: { code: 'github-trending-daily/invalid-reason', message: 'unsupported trigger reason', details: { allowed: [...CLIENT_REASONS] } } };
        }
        return { ok: true, value: coordinator.trigger(reason) };
      }
      if (endpoint === 'status') {
        return { ok: true, value: { ...coordinator.status(), lastRun: state.lastRun, lastSuccess: state.lastSuccess, updatedAt: state.updatedAt } };
      }
      return { ok: false, error: { code: 'github-trending-daily/unknown-endpoint', message: `unknown endpoint: ${String(endpoint)}`, details: {} } };
    } catch (error) {
      logError('RPC handler failed', error);
      return { ok: false, error: { code: 'github-trending-daily/internal', message: String(error && error.message ? error.message : error), details: {} } };
    }
  };
  // DSH 0.3.0-rc.4 refuses `connection.rpc.handle()` from a Host plugin ("connection: RPC
  // channels require a WebServer"). The carrier helper falls back to the same channel on
  // `webServer`, so a rejected registry degrades the Client triggers instead of killing the
  // fiber — the startup and wake syncs must keep working either way.
  let channel = null;
  try {
    channel = registerHostChannel(ctx, CHANNEL, rpcHandler, { logger: { warn: logWarn } });
    logInfo(`client trigger channel ready via ${channel.mode}`);
  } catch (error) {
    logWarn('client trigger channel unavailable; lifecycle syncs still run:', error && error.message ? error.message : error);
  }

  ctx.effect(() => {
    const startupTimer = setTimeout(() => { if (!disposed) coordinator.trigger('startup'); }, options.startupDelayMs);
    let lastWall = Date.now();
    let lastMono = process.hrtime.bigint();
    const wakeTimer = setInterval(() => {
      const wallNow = Date.now();
      const monoNow = process.hrtime.bigint();
      const wallDelta = wallNow - lastWall;
      const monoDelta = Number(monoNow - lastMono) / 1e6;
      lastWall = wallNow;
      lastMono = monoNow;
      const drift = wallDelta - monoDelta;
      if (drift >= options.wakeDriftThresholdMs) {
        logInfo(`system wake detected (wall-clock drift ${Math.round(drift)}ms) — scheduling sync`);
        coordinator.trigger('system-wake');
      }
    }, options.wakeCheckIntervalMs);
    return async () => {
      disposed = true;
      clearTimeout(startupTimer);
      clearInterval(wakeTimer);
      coordinator.dispose();
      stopChild(activeChild, 'SIGTERM');
      const dying = activeChild;
      if (dying) {
        await new Promise((resolve) => {
          const timer = setTimeout(() => { stopChild(dying, 'SIGKILL'); resolve(); }, Math.min(2000, options.killGraceMs));
          dying.once('close', () => { clearTimeout(timer); resolve(); });
        });
      }
      try { await llmBridge.close(); } catch (error) { logWarn('LLM bridge close failed', error); }
      if (channel) {
        try { channel.dispose(); } catch (error) { logWarn('RPC channel dispose failed', error); }
      }
    };
  }, 'github-trending-daily: background lifecycle');

  logInfo(`plugin active · repo=${repoDir} · python=${python} · startup=${options.startupDelayMs}ms · wakeCheck=${options.wakeCheckIntervalMs}ms · focusCooldown=${options.focusCooldownMs}ms`);
}

export default { name, version, inject, apply };
