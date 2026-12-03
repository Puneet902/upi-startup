import { parseCheckout, type Checkout } from './validate';

export const API_BASE: string = (import.meta.env.VITE_API_BASE ?? 'http://localhost:8003').replace(/\/+$/, '');
const TIMEOUT_MS = 10_000;

export type ApiErrorKind = 'not_found' | 'rate_limited' | 'bad_request' | 'forbidden' | 'invalid' | 'network' | 'server';
export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  constructor(kind: ApiErrorKind, message: string) {
    super(message);
    this.kind = kind;
  }
}

export const SCENARIOS = [
  'paid',
  'paid_wrong_amount',
  'paid_late',
  'paid_twice',
  'callback_lost',
  'callback_forged',
  'adapter_down',
  'payee_mismatch',
] as const;
export type Scenario = (typeof SCENARIOS)[number];

async function request(method: 'GET' | 'POST', path: string, body?: unknown): Promise<Response> {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  try {
    const init: RequestInit = { method, credentials: 'omit', signal: ctl.signal, headers: { 'Content-Type': 'application/json' } };
    if (body !== undefined) init.body = JSON.stringify(body);
    return await fetch(`${API_BASE}${path}`, init);
  } catch {
    throw new ApiError('network', 'Network error');
  } finally {
    clearTimeout(timer);
  }
}

async function errorMessage(res: Response): Promise<string | undefined> {
  try {
    const j: unknown = await res.json();
    if (typeof j === 'object' && j !== null && 'error' in j) {
      const e = (j as { error: unknown }).error;
      if (typeof e === 'object' && e !== null && 'message' in e && typeof (e as { message: unknown }).message === 'string') {
        return (e as { message: string }).message;
      }
    }
  } catch {
    /* ignore */
  }
  return undefined;
}

async function fail(res: Response): Promise<never> {
  if (res.status === 404) throw new ApiError('not_found', 'This payment link is not valid.');
  if (res.status === 429) throw new ApiError('rate_limited', 'Too many attempts. Please wait a minute and try again.');
  if (res.status === 403) throw new ApiError('forbidden', 'Not available.');
  if (res.status === 400) throw new ApiError('bad_request', (await errorMessage(res)) ?? 'Please check the details and try again.');
  throw new ApiError('server', 'Something went wrong.');
}

export async function fetchCheckout(token: string): Promise<Checkout> {
  const res = await request('GET', `/v1/checkout/${encodeURIComponent(token)}`);
  if (!res.ok) return fail(res);
  let json: unknown;
  try {
    json = await res.json();
  } catch {
    throw new ApiError('invalid', 'Unexpected response');
  }
  const parsed = parseCheckout(json);
  if (!parsed) throw new ApiError('invalid', 'Unexpected response');
  return parsed;
}

export async function simulate(token: string, scenario: Scenario): Promise<void> {
  const res = await request('POST', `/v1/checkout/${encodeURIComponent(token)}/simulate`, { scenario });
  if (res.status !== 202) await fail(res);
}

export async function claimUtr(token: string, utr: string): Promise<void> {
  const res = await request('POST', `/v1/checkout/${encodeURIComponent(token)}/utr-claims`, { utr });
  if (res.status !== 202) await fail(res);
}
