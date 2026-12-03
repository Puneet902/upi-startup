import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, fetchCheckout } from './api';
import type { Checkout } from './validate';

export const POLL_MS = 3000;
export const BACKOFF_MS = 10_000;
export const BACKOFF_AFTER = 5;
const TERMINAL = ['paid', 'expired', 'cancelled'];

export type LoadError = 'invalid_link' | 'generic';

export interface CheckoutState {
  data: Checkout | null;
  error: LoadError | null;
  reconnecting: boolean;
  refresh: () => void;
}

export function useCheckout(token: string | null): CheckoutState {
  const [data, setData] = useState<Checkout | null>(null);
  const [error, setError] = useState<LoadError | null>(token ? null : 'invalid_link');
  const [reconnecting, setReconnecting] = useState(false);
  const tickRef = useRef<() => void>(() => undefined);

  useEffect(() => {
    if (!token) return;
    let stopped = false;
    let inflight = false;
    let failures = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const tick = (): void => {
      if (stopped || inflight || document.hidden) return;
      clearTimeout(timer);
      inflight = true;
      fetchCheckout(token)
        .then((d) => {
          failures = 0;
          setReconnecting(false);
          setData(d);
          setError(null);
          if (TERMINAL.includes(d.status)) stopped = true;
        })
        .catch((e: unknown) => {
          if (e instanceof ApiError && e.kind === 'not_found') {
            stopped = true;
            setError('invalid_link');
          } else if (e instanceof ApiError && (e.kind === 'invalid' || e.kind === 'bad_request')) {
            stopped = true;
            setError('generic');
          } else {
            failures += 1;
            if (failures >= BACKOFF_AFTER) setReconnecting(true);
          }
        })
        .finally(() => {
          inflight = false;
          if (stopped) return;
          timer = setTimeout(tick, failures >= BACKOFF_AFTER ? BACKOFF_MS : POLL_MS);
        });
    };
    tickRef.current = () => {
      clearTimeout(timer);
      tick();
    };
    const onVisibility = (): void => {
      if (!document.hidden) tickRef.current();
    };
    document.addEventListener('visibilitychange', onVisibility);
    tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [token]);

  const refresh = useCallback(() => {
    tickRef.current();
  }, []);

  return { data, error: token ? error : 'invalid_link', reconnecting, refresh };
}
