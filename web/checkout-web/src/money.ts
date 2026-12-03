/** Format integer paise as ₹1,234.50 using integer math only. */
export function formatPaise(paise: number): string {
  if (!Number.isSafeInteger(paise) || paise < 0) throw new RangeError('paise must be a non-negative integer');
  const rupees = Math.floor(paise / 100);
  const rem = paise % 100;
  return `₹${new Intl.NumberFormat('en-IN').format(rupees)}.${String(rem).padStart(2, '0')}`;
}
