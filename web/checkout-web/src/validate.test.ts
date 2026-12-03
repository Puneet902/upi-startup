import { describe, expect, it } from 'vitest';
import { payload } from './fixtures';
import { parseCheckout } from './validate';

describe('parseCheckout', () => {
  it('accepts a good payload and ignores unknown fields', () => {
    const c = parseCheckout(payload());
    expect(c?.merchant.display_name).toBe('Acme Store');
    expect(c).not.toHaveProperty('extra_unknown');
  });
  it('rejects a missing required field', () => {
    const p = payload();
    delete p['payee'];
    expect(parseCheckout(p)).toBeNull();
  });
  it('rejects ill-typed amounts and unknown status', () => {
    expect(parseCheckout(payload({ amount_paise: 1.5 }))).toBeNull();
    expect(parseCheckout(payload({ status: 'weird' }))).toBeNull();
  });
  it('rejects a bad qr scheme', () => {
    expect(parseCheckout(payload({ qr_data_uri: 'https://evil/x.svg' }))).toBeNull();
    expect(parseCheckout(payload({ qr_data_uri: 'data:image/svg+xml;base64,<script>' }))).toBeNull();
  });
  it('rejects a bad intent scheme', () => {
    expect(parseCheckout(payload({ upi_intent_url: 'javascript:alert(1)' }))).toBeNull();
    expect(parseCheckout(payload({ app_intents: { phonepe: 'https://x', gpay: 'tez://a', paytm: 'paytmmp://a' } }))).toBeNull();
  });
  it('drops a non-https return_url and keeps https only when paid', () => {
    expect(parseCheckout(payload({ status: 'paid', return_url: 'http://evil.example/x' }))?.return_url).toBeUndefined();
    expect(parseCheckout(payload({ status: 'paid', return_url: 'javascript:alert(1)' }))?.return_url).toBeUndefined();
    expect(parseCheckout(payload({ status: 'paid', return_url: 'https://shop.example/done' }))?.return_url).toBe('https://shop.example/done');
    expect(parseCheckout(payload({ status: 'awaiting_payment', return_url: 'https://shop.example/done' }))?.return_url).toBeUndefined();
  });
});
