export function tokenFromPath(pathname: string): string | null {
  const m = /^\/c\/([^/]+)\/?$/.exec(pathname);
  const t = m?.[1];
  return t !== undefined && /^[A-Za-z0-9_-]{20,64}$/.test(t) ? t : null;
}
