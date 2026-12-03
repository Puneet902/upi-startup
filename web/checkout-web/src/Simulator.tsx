import { useState } from 'react';
import { SCENARIOS, simulate, type Scenario } from './api';

export function Simulator({ token, onDone, livemode }: { token: string; onDone: () => void; livemode: boolean }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  if (livemode) return null;

  const run = (s: Scenario): void => {
    setBusy(true);
    setMsg('');
    simulate(token, s)
      .then(() => {
        setMsg(`Sent: ${s}`);
      })
      .catch(() => {
        setMsg('Simulation failed.');
      })
      .finally(() => {
        setBusy(false);
        onDone();
      });
  };

  return (
    <section className="sim" aria-label="Simulator">
      <h2>Simulator</h2>
      <div className="sim-grid">
        {SCENARIOS.map((s) => (
          <button key={s} type="button" className="btn small" disabled={busy} onClick={() => { run(s); }}>
            {s}
          </button>
        ))}
      </div>
      {msg && <p className="muted">{msg}</p>}
    </section>
  );
}
