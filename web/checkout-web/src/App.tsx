import { useEffect, useState } from 'react';
import { formatPaise } from './money';
import { navigateTo } from './nav';
import { Simulator } from './Simulator';
import { tokenFromPath } from './token';
import { UtrForm } from './UtrForm';
import { useCheckout } from './useCheckout';
import { isSafeReturnUrl, type Checkout, type Status } from './validate';

const STUCK_AFTER_MS = 60_000;
const REDIRECT_MS = 3000;
const ACTIVE: Status[] = ['created', 'awaiting_payment', 'confirming', 'needs_attention'];

function countdown(expiresAt: string, now: number): string {
  const s = Math.max(0, Math.floor((Date.parse(expiresAt) - now) / 1000));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}

function isDesktop(): boolean {
  const touch = 'ontouchstart' in window || navigator.maxTouchPoints > 0;
  const wide = typeof window.matchMedia === 'function' && window.matchMedia('(min-width: 768px)').matches;
  return !touch && wide;
}

function statusText(s: Status): string {
  switch (s) {
    case 'created':
    case 'awaiting_payment':
      return 'Waiting for payment';
    case 'confirming':
      return "We're checking with the bank…";
    case 'paid':
      return 'Payment received';
    case 'expired':
      return 'This payment link has expired';
    case 'cancelled':
      return 'This payment was cancelled';
    case 'needs_attention':
      return 'Your payment is being reviewed';
  }
}

function Pay({ d }: { d: Checkout }) {
  const [desktop] = useState(isDesktop);
  const buttons = (
    <div className="apps">
      <a className="btn" href={d.app_intents.phonepe}>PhonePe</a>
      <a className="btn" href={d.app_intents.gpay}>Google Pay</a>
      <a className="btn" href={d.app_intents.paytm}>Paytm</a>
      <a className="btn secondary" href={d.upi_intent_url}>Other UPI app</a>
    </div>
  );
  if (!desktop) return buttons;
  return (
    <>
      <img className="qr" src={d.qr_data_uri} alt="Scan with any UPI app to pay" width={240} height={240} />
      <details>
        <summary>Pay with an app on this device</summary>
        {buttons}
      </details>
    </>
  );
}

function Body({ d, token, refresh }: { d: Checkout; token: string; refresh: () => void }) {
  const [now, setNow] = useState(() => Date.now());
  const [stuck, setStuck] = useState(false);
  const [showHelp, setShowHelp] = useState(false);
  const active = ACTIVE.includes(d.status);

  useEffect(() => {
    if (!active) return;
    const i = setInterval(() => { setNow(Date.now()); }, 1000);
    return () => { clearInterval(i); };
  }, [active]);
  useEffect(() => {
    const t = setTimeout(() => { setStuck(true); }, STUCK_AFTER_MS);
    return () => { clearTimeout(t); };
  }, []);
  const redirect = d.status === 'paid' && d.return_url && isSafeReturnUrl(d.return_url) ? d.return_url : null;
  useEffect(() => {
    if (!redirect) return;
    const t = setTimeout(() => { navigateTo(redirect); }, REDIRECT_MS);
    return () => { clearTimeout(t); };
  }, [redirect]);

  const waiting = d.status === 'created' || d.status === 'awaiting_payment';
  return (
    <>
      {!d.livemode && <div className="banner">TEST MODE</div>}
      <main className="card">
        <p className="merchant">{d.merchant.display_name}</p>
        <p className="amount">{formatPaise(d.payable_amount_paise)}</p>
        {d.reference && <p className="muted">Order: {d.reference}</p>}
        <h1 className="status">{statusText(d.status)}</h1>

        {waiting && (
          <>
            <p className="payee">
              Paying <strong>{d.payee.name}</strong> ({d.payee.vpa})
              <br />
              <span className="muted">Check that your UPI app shows this name.</span>
            </p>
            <p className="muted">Time left: {countdown(d.expires_at, now)}</p>
            <Pay d={d} />
          </>
        )}
        {d.status === 'confirming' && <p>Please keep this page open. This can take a minute.</p>}
        {d.status === 'paid' && (
          <p>
            Thank you.{' '}
            {redirect ? (
              <>You will be redirected shortly. <a href={redirect}>Continue now</a></>
            ) : null}
          </p>
        )}
        {d.status === 'needs_attention' && <p>Your payment is being reviewed; the merchant will contact you.</p>}
        {d.status === 'expired' && <p>Please go back to the merchant and start again.</p>}
        {d.status === 'cancelled' && <p>Please go back to the merchant if you still want to pay.</p>}

        {stuck && (d.status === 'confirming' || waiting) && (
          <div className="help">
            {showHelp ? (
              <UtrForm token={token} />
            ) : (
              <button type="button" className="link" onClick={() => { setShowHelp(true); }}>
                Paid but stuck? Get help
              </button>
            )}
          </div>
        )}
        <Simulator token={token} livemode={d.livemode} onDone={refresh} />
        <p className="foot">
          <a href={`mailto:abuse@directupi.in?subject=${encodeURIComponent(`Report merchant: ${d.reference ?? 'no reference'}`)}`}>
            Report this merchant
          </a>
        </p>
      </main>
    </>
  );
}

export function App() {
  const token = tokenFromPath(window.location.pathname);
  const { data, error, reconnecting, refresh } = useCheckout(token);

  let content;
  if (error === 'invalid_link') content = <main className="card"><h1>This payment link is not valid.</h1></main>;
  else if (error) content = <main className="card"><h1>Something went wrong.</h1><p>Please go back to the merchant and try again.</p></main>;
  else if (!data || !token) content = <main className="card"><p>Loading&hellip;</p></main>;
  else content = <Body d={data} token={token} refresh={refresh} />;

  return (
    <>
      {content}
      {reconnecting && <p className="reconnect">Reconnecting&hellip;</p>}
      <div className="sr-only" role="status" aria-live="polite">
        {data ? statusText(data.status) : ''}
      </div>
    </>
  );
}
