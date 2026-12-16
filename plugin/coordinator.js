/**
 * Single-flight, coalescing scheduler for GitHub Trending Daily.
 * Pure state machine with injectable clock/runner so it is testable without DSH.
 */

export const FOCUS_REASONS = Object.freeze(['window-active', 'window-visible', 'network-online']);
const FOCUS = new Set(FOCUS_REASONS);

export class SyncCoordinator {
  constructor(options = {}) {
    if (typeof options.run !== 'function') throw new TypeError('SyncCoordinator requires a run(reason) function');
    this.run = options.run;
    this.now = options.now || (() => Date.now());
    this.focusCooldownMs = Math.max(0, Number(options.focusCooldownMs ?? 180_000));
    this.logger = options.logger || console;
    this.running = false;
    this.pending = null;
    this.current = null;
    this.last = null;
    this.lastAttemptAt = 0;
    this.lastSuccessAt = 0;
    this.startedCount = 0;
    this.disposed = false;
    this.idleResolvers = [];
  }

  /**
   * Request a sync. Startup, system-wake and manual triggers are immediate (or queued as one pending reason).
   * Focus/visibility/network triggers are dropped while a sync is running and share a cooldown.
   */
  trigger(reason = 'manual') {
    if (this.disposed) return { accepted: false, outcome: 'disposed', reason };
    const focus = FOCUS.has(reason);
    const now = this.now();
    if (focus) {
      if (this.running) return { accepted: false, outcome: 'coalesced', reason, detail: 'sync-running' };
      // Cooldown is anchored to the last successful run only. A failed attempt must not
      // silence recovery triggers such as network-online or returning to a DSH window.
      const elapsed = now - this.lastSuccessAt;
      if (elapsed < this.focusCooldownMs) {
        return { accepted: false, outcome: 'cooldown', reason, retryAfterMs: this.focusCooldownMs - elapsed };
      }
    }
    if (reason === 'startup') {
      if (this.running) {
        return { accepted: false, outcome: 'coalesced', reason, detail: 'covered-by-active-sync' };
      }
      // A focus/network run may have finished before the delayed startup timer fires.
      // A successful sync already satisfies the initial check for this plugin activation.
      if (this.startedCount > 0 && this.last && this.last.ok) {
        return { accepted: false, outcome: 'coalesced', reason, detail: 'already-synced-since-activation' };
      }
    }
    if (this.running) {
      // All non-focus triggers arriving during a run collapse into one follow-up.
      if (this.pending === null) this.pending = reason;
      else if (reason === 'system-wake' && this.pending !== 'system-wake') this.pending = reason;
      return { accepted: true, outcome: 'queued', reason, pending: this.pending };
    }
    this._start(reason);
    return { accepted: true, outcome: 'started', reason };
  }

  _start(reason) {
    const startedAtMs = this.now();
    this.running = true;
    this.startedCount += 1;
    this.lastAttemptAt = startedAtMs;
    this.current = { reason, startedAtMs };
    void (async () => {
      let outcome = null;
      let error = null;
      try {
        outcome = await this.run(reason);
      } catch (caught) {
        error = caught;
        this.logger.error('[github-trending-daily] sync runner threw', caught);
      }
      const endedAtMs = this.now();
      const ok = Boolean(outcome && outcome.ok === true);
      if (ok) this.lastSuccessAt = endedAtMs;
      this.last = {
        reason,
        ok,
        startedAtMs,
        endedAtMs,
        durationMs: Math.max(0, endedAtMs - startedAtMs),
        ...(error ? { error: String(error && error.message ? error.message : error) } : { outcome }),
      };
      this.current = null;
      this.running = false;
      if (this.pending !== null && !this.disposed) {
        const next = this.pending;
        this.pending = null;
        this._start(next);
        return;
      }
      this.pending = null;
      this._resolveIdle();
    })();
  }

  _resolveIdle() {
    const waiters = this.idleResolvers.splice(0);
    for (const resolve of waiters) resolve();
  }

  /** Resolves once no run is active and no queued follow-up remains. */
  whenIdle() {
    if (!this.running && this.pending === null) return Promise.resolve();
    return new Promise((resolve) => { this.idleResolvers.push(resolve); });
  }

  dispose() {
    this.disposed = true;
    this.pending = null;
  }

  status() {
    return {
      running: this.running,
      current: this.current,
      pending: this.pending,
      startedCount: this.startedCount,
      lastAttemptAt: this.lastAttemptAt || null,
      lastSuccessAt: this.lastSuccessAt || null,
      focusCooldownMs: this.focusCooldownMs,
      last: this.last,
    };
  }
}

export default SyncCoordinator;
