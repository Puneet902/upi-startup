export function normalizeUtr(input: string): string {
  return input.replace(/\s+/g, '');
}
export function isValidUtr(input: string): boolean {
  return /^\d{12}$/.test(normalizeUtr(input));
}
