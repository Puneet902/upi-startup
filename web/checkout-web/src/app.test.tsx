import { act, render, renderHook, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { payload } from './fixtures';
import { useCheckout } from './useCheckout';

const navigateTo = vi.hoisted(() => vi.fn());
vi.mock('./nav', () => ({ navigateTo }));

const TOKEN = 'abcdefghijklmnopqrstuvwxyz012345';
let status = 'awaiting_payment';
let extra: Record<string, unknown> = {};
let fetchMock: ReturnType<typeof vi.fn>;

function setHidden(h: boolean): void {
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => h });
  document.dispatchEvent(new Event('visibilitychange'));
}

beforeEach(() => {
  vi.useFakeTimers();
  status = 'awaiting_payment';
  extra = {};
  navigateTo.mockClear();
  fetchMock = vi.fn(() =>
    Promise.resolve(new Response(JSON.stringify(payload({ status, ...extra })), { status: 200 })),
  );
  vi.stubGlobal('fetch', fetchMock);
  window.history.pushState({}, '', `/c/${TOKEN}`);
  setHidden(false);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

describe('polling', () => {
  it('goes waiting -> confirming -> paid, schedules redirect, stops polling', async () => {
    render(<App />);
    await advance(0);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Waiting for payment');

    status = 'confirming';
    await advance(3000);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toContain('checking with the bank');

    status = 'paid';
    extra = { return_url: 'https://shop.example/done' };
    await advance(3000);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Payment received');
    expect(screen.getByText('Continue now').getAttribute('href')).toBe('https://shop.example/done');

    const calls = fetchMock.mock.calls.length;
    await advance(2999);
    expect(navigateTo).not.toHaveBeenCalled();
    await advance(1);
    expect(navigateTo).toHaveBeenCalledWith('https://shop.example/done');
    await advance(30_000);
    expect(fetchMock.mock.calls.length).toBe(calls);
  });

  it('stops at expired', async () => {
    status = 'expired';
    render(<App />);
    await advance(0);
    const n = fetchMock.mock.calls.length;
    await advance(20_000);
    expect(fetchMock.mock.calls.length).toBe(n);
  });

  it('pauses when hidden and resumes immediately on visibility', async () => {
    render(<App />);
    await advance(0);
    setHidden(true);
    const n = fetchMock.mock.calls.length;
    await advance(20_000);
    expect(fetchMock.mock.calls.length).toBe(n);
    setHidden(false);
    await advance(0);
    expect(fetchMock.mock.calls.length).toBe(n + 1);
  });

  it('backs off to 10s after 5 failures and shows reconnecting', async () => {
    fetchMock.mockImplementation(() => Promise.reject(new TypeError('offline')));
    const { result } = renderHook(() => useCheckout(TOKEN));
    await advance(0);
    await advance(12_000); // 5 failures by t=12s
    expect(result.current.reconnecting).toBe(true);
    const n = fetchMock.mock.calls.length;
    await advance(9000);
    expect(fetchMock.mock.calls.length).toBe(n);
    await advance(1000);
    expect(fetchMock.mock.calls.length).toBe(n + 1);
  });

  it('shows invalid-link screen for bad token without fetching', async () => {
    window.history.pushState({}, '', '/c/short');
    render(<App />);
    await advance(0);
    expect(screen.getByText('This payment link is not valid.')).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('simulator', () => {
  it('is rendered in test mode', async () => {
    render(<App />);
    await advance(0);
    expect(screen.getByLabelText('Simulator')).toBeTruthy();
    expect(screen.getByText('TEST MODE')).toBeTruthy();
  });
  it('is absent in live mode', async () => {
    extra = { livemode: true };
    render(<App />);
    await advance(0);
    expect(screen.queryByLabelText('Simulator')).toBeNull();
    expect(screen.queryByText('TEST MODE')).toBeNull();
    expect(screen.getByText('PhonePe')).toBeTruthy();
  });
});
