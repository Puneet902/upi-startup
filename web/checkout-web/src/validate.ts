export const STATUSES = ['created', 'awaiting_payment', 'confirming', 'paid', 'expired', 'cancelled', 'needs_attention'] as const;
export type Status = (typeof STATUSES)[number];

export interface Checkout {
  merchant: { display_name: string };
  payee: { name: string; vpa: string; vpa_masked: string };
  amount_paise: number;
  payable_amount_paise: number;
  reference?: string;
  upi_intent_url: string;
  app_intents: { phonepe: string; gpay: string; paytm: string };
  qr_data_uri: string;
  expires_at: string;
  status: Status;
  livemode: boolean;
  return_url?: string;
}

const QR_PREFIX = 'data:image/svg+xml;base64,';
const INTENT_SCHEMES = ['upi:', 'phonepe:', 'tez:', 'paytmmp:'];

type Rec = Record<string, unknown>;
const isRec = (v: unknown): v is Rec => typeof v === 'object' && v !== null && !Array.isArray(v);
const isStr = (v: unknown): v is string => typeof v === 'string' && v.length > 0;
const isPaise = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;

export function isSafeIntentUrl(v: unknown): v is string {
  if (typeof v !== 'string') return false;
  const lower = v.toLowerCase();
  return INTENT_SCHEMES.some((s) => lower.startsWith(s));
}

export function isSafeQr(v: unknown): v is string {
  return typeof v === 'string' && v.startsWith(QR_PREFIX) && /^[A-Za-z0-9+/=]+$/.test(v.slice(QR_PREFIX.length));
}

export function isSafeReturnUrl(v: unknown): v is string {
  if (typeof v !== 'string') return false;
  let u: URL;
  try {
    u = new URL(v);
  } catch {
    return false;
  }
  if (u.protocol === 'https:') return true;
  return import.meta.env.DEV && u.protocol === 'http:' && u.hostname === 'localhost';
}

/** Returns a validated Checkout, or null if anything required is missing or ill-typed. Unknown fields are dropped. */
export function parseCheckout(raw: unknown): Checkout | null {
  if (!isRec(raw)) return null;
  const { merchant, payee, app_intents: ai } = raw;
  if (!isRec(merchant) || !isStr(merchant['display_name'])) return null;
  if (!isRec(payee) || !isStr(payee['name']) || !isStr(payee['vpa']) || !isStr(payee['vpa_masked'])) return null;
  if (!isRec(ai)) return null;
  const phonepe = ai['phonepe'];
  const gpay = ai['gpay'];
  const paytm = ai['paytm'];
  if (!isSafeIntentUrl(phonepe) || !isSafeIntentUrl(gpay) || !isSafeIntentUrl(paytm)) return null;
  const amount = raw['amount_paise'];
  const payable = raw['payable_amount_paise'];
  if (!isPaise(amount) || !isPaise(payable)) return null;
  const intent = raw['upi_intent_url'];
  if (!isSafeIntentUrl(intent)) return null;
  const qr = raw['qr_data_uri'];
  if (!isSafeQr(qr)) return null;
  const expires = raw['expires_at'];
  if (!isStr(expires) || Number.isNaN(Date.parse(expires))) return null;
  const status = raw['status'];
  if (typeof status !== 'string' || !(STATUSES as readonly string[]).includes(status)) return null;
  const livemode = raw['livemode'];
  if (typeof livemode !== 'boolean') return null;
  const reference = raw['reference'];
  if (reference !== undefined && reference !== null && typeof reference !== 'string') return null;
  const returnUrl = raw['return_url'];
  if (returnUrl !== undefined && returnUrl !== null && typeof returnUrl !== 'string') return null;

  const out: Checkout = {
    merchant: { display_name: merchant['display_name'] },
    payee: { name: payee['name'], vpa: payee['vpa'], vpa_masked: payee['vpa_masked'] },
    amount_paise: amount,
    payable_amount_paise: payable,
    upi_intent_url: intent,
    app_intents: { phonepe, gpay, paytm },
    qr_data_uri: qr,
    expires_at: expires,
    status: status as Status,
    livemode,
  };
  if (typeof reference === 'string' && reference !== '') out.reference = reference;
  // An unsafe return_url is dropped (never followed) rather than failing the whole page.
  if (status === 'paid' && isSafeReturnUrl(returnUrl)) out.return_url = returnUrl;
  return out;
}
