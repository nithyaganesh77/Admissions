import { useEffect, useRef } from 'react';

/**
 * Automatically invokes the provided refresh callback every `intervalMs` while the tab is visible.
 * Skips overlapping requests and pauses polling when the tab is hidden to avoid unnecessary API traffic.
 */
export function useAutoRefresh(
  callback: () => Promise<void> | void,
  intervalMs = 15000,
  enabled = true
): void {
  const callbackRef = useRef(callback);
  const inFlightRef = useRef(false);
  const lastRunRef = useRef<number>(Date.now());

  useEffect(() => {
    callbackRef.current = callback;
  }, [callback]);

  useEffect(() => {
    if (!enabled) return;

    const trigger = async () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
        return;
      }
      if (inFlightRef.current) {
        return;
      }
      inFlightRef.current = true;
      lastRunRef.current = Date.now();
      try {
        await callbackRef.current();
      } finally {
        inFlightRef.current = false;
      }
    };

    const timer = window.setInterval(() => {
      void trigger();
    }, intervalMs);

    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible' && Date.now() - lastRunRef.current >= intervalMs) {
        void trigger();
      }
    };
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisibilityChange);
    }

    return () => {
      window.clearInterval(timer);
      if (typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', onVisibilityChange);
      }
    };
  }, [intervalMs, enabled]);
}
