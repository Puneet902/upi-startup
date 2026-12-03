import { describe, expect, it } from 'vitest';
import { formatPaise } from './money';
import { isValidUtr, normalizeUtr } from './utr';

describe('formatPaise', () => {
  it.each([
    [0, '₹0.00'],
    [1, '₹0.01'],
    [100, '₹1.00'],
    [99999, '₹999.99'],
    [123450, '₹1,234.50'],
    [123456789, '₹12,34,567.89'],
  ])('%i -> %s', (p, s) => {
    expect(formatPaise(p)).toBe(s);
  });
  it('rejects non-integers', () => {
    expect(() => formatPaise(1.5)).toThrow();
    expect(() => formatPaise(-1)).toThrow();
  });
});

describe('utr', () => {
  it('strips spaces and validates 12 digits', () => {
    expect(normalizeUtr(' 1234 5678 9012 ')).toBe('123456789012');
    expect(isValidUtr('1234 5678 9012')).toBe(true);
    expect(isValidUtr('12345678901')).toBe(false);
    expect(isValidUtr('12345678901a')).toBe(false);
    expect(isValidUtr('1234567890123')).toBe(false);
  });
});
