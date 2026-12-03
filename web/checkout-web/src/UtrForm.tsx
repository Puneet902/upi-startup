import { useState, type FormEvent } from 'react';
import { ApiError, claimUtr } from './api';
import { isValidUtr, normalizeUtr } from './utr';

export function UtrForm({ token }: { token: string }) {
  const [utr, setUtr] = useState('');
  const [msg, setMsg] = useState('');
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  const submit = (e: FormEvent): void => {
    e.preventDefault();
    if (!isValidUtr(utr)) {
      setMsg('Enter the 12-digit UTR / reference number from your UPI app.');
      return;
    }
    setBusy(true);
    setMsg('');
    claimUtr(token, normalizeUtr(utr))
      .then(() => {
        setDone(true);
      })
      .catch((err: unknown) => {
        setMsg(err instanceof ApiError ? err.message : 'Something went wrong. Please try again.');
      })
      .finally(() => {
        setBusy(false);
      });
  };

  if (done) {
    return <p role="status">We received your reference number. This does not confirm your payment; we will check it against the bank&apos;s records.</p>;
  }
  return (
    <form onSubmit={submit} className="utr" noValidate>
      <p>
        If money left your account but this page has not updated, your bank automatically reverses failed debits within
        one working day (T+1). You can also send us the UTR from your UPI app so we can look into it.
      </p>
      <label htmlFor="utr">UTR (12 digits)</label>
      <input id="utr" inputMode="numeric" autoComplete="off" value={utr} onChange={(e) => { setUtr(e.target.value); }} />
      {msg && <p role="alert" className="err">{msg}</p>}
      <button type="submit" className="btn" disabled={busy}>Send reference number</button>
    </form>
  );
}
