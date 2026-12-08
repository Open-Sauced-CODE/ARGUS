import { useEffect, useRef, useState } from 'react';

export interface LiveData<T> {
  data: T;
  /** True until the first load finishes, and while a refresh is in flight. */
  loading: boolean;
  /** True once at least one load succeeded (data is real, not the initial placeholder). */
  loaded: boolean;
  /** Message of the latest failed load; cleared by the next success. */
  error: string | null;
  reload: () => void;
}

/**
 * Load page data and keep the last good result when a refresh fails.
 *
 * `initial` renders before the first response: empty against a local agent, the fictional
 * sample on the showcase (see getInitial* in api/index.ts). A failed refresh never replaces
 * data with a fallback; the page shows `error` next to whatever it last loaded.
 */
export function useLiveData<T>(load: () => Promise<T>, deps: unknown[], initial: () => T): LiveData<T> {
  const [data, setData] = useState<T>(initial);
  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);
  const loadRef = useRef(load);
  loadRef.current = load;

  useEffect(() => {
    let active = true;
    setLoading(true);
    loadRef
      .current()
      .then((next) => {
        if (!active) return;
        setData(next);
        setLoaded(true);
        setError(null);
      })
      .catch((err: any) => {
        if (!active || err?.name === 'AbortError') return;
        setError(err?.message || String(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce]);

  return { data, loading, loaded, error, reload: () => setNonce((n) => n + 1) };
}
