/**
 * Client half of the GitHub Trending Daily DSH plugin: no visible slots, no DOM outside its listeners.
 * Reports real window reactivation to the Host through DSH's authenticated generic RPC channel.
 * This works in the served Web GUI and in the Desktop renderer because it uses the DSH connection,
 * never a hard-coded localhost port.
 */
window.__ModuleLoader__.load({
  id: '@local/dsh-github-trending-daily',
  factory() {
    const CHANNEL = '/github-trending-daily';
    const DEBOUNCE_MS = 650;
    return {
      inject: ['connection'],
      apply(ctx) {
        let timer = null;
        let pendingReason = null;
        let disposed = false;

        function flush() {
          timer = null;
          const reason = pendingReason;
          pendingReason = null;
          if (disposed || !reason) return;
          try {
            const result = ctx.connection.rpc.call(CHANNEL, 'trigger', { reason });
            if (result && typeof result.catch === 'function') {
              result.catch((error) => console.debug('[github-trending-daily] host trigger unavailable:', error));
            }
          } catch (error) {
            console.debug('[github-trending-daily] host trigger unavailable:', error);
          }
        }

        function queue(reason) {
          if (disposed) return;
          // Between focus and visibility events for the same reactivation, keep the more descriptive focus reason.
          if (pendingReason === null || reason === 'window-active') pendingReason = reason;
          if (timer === null) timer = setTimeout(flush, DEBOUNCE_MS);
        }

        function onVisibility() {
          if (document.visibilityState === 'visible') queue('window-visible');
        }
        function onFocus() {
          if (document.visibilityState !== 'hidden') queue('window-active');
        }
        function onOnline() {
          queue('network-online');
        }
        function onPageShow(event) {
          if (event && event.persisted) queue('window-visible');
        }

        document.addEventListener('visibilitychange', onVisibility);
        window.addEventListener('focus', onFocus);
        window.addEventListener('online', onOnline);
        window.addEventListener('pageshow', onPageShow);
        ctx.effect(() => () => {
          disposed = true;
          if (timer !== null) clearTimeout(timer);
          timer = null;
          pendingReason = null;
          document.removeEventListener('visibilitychange', onVisibility);
          window.removeEventListener('focus', onFocus);
          window.removeEventListener('online', onOnline);
          window.removeEventListener('pageshow', onPageShow);
        }, 'github-trending-daily: reactivation listeners');
      },
    };
  },
});

