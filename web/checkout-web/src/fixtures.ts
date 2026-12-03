export function payload(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    merchant: { display_name: 'Acme Store' },
    payee: { name: 'Acme Pvt Ltd', vpa: 'acme@okbank', vpa_masked: 'a***@okbank' },
    amount_paise: 123450,
    payable_amount_paise: 123451,
    reference: 'ORD-1',
    upi_intent_url: 'upi://pay?pa=acme@okbank&am=1234.51',
    app_intents: { phonepe: 'phonepe://pay?x=1', gpay: 'tez://upi/pay?x=1', paytm: 'paytmmp://pay?x=1' },
    qr_data_uri: 'data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=',
    expires_at: '2030-01-01T00:00:00Z',
    status: 'awaiting_payment',
    livemode: false,
    extra_unknown: 1,
    ...over,
  };
}
