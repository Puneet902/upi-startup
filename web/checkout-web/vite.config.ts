/// <reference types="vitest/config" />
import { defineConfig } from 'vite';

// Same policy as deploy/headers.md. Dev needs a little extra: Vite injects <style> tags and an HMR websocket.
const devCsp = [
  "default-src 'none'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "connect-src http://localhost:8003 ws://localhost:5173",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-ancestors 'none'",
].join('; ');

export default defineConfig({
  server: {
    port: 5173,
    headers: {
      'Content-Security-Policy': devCsp,
      'Referrer-Policy': 'no-referrer',
      'X-Content-Type-Options': 'nosniff',
    },
  },
  build: {
    target: 'es2020',
    modulePreload: { polyfill: false },
    assetsInlineLimit: 0,
    sourcemap: false,
  },
  test: {
    environment: 'jsdom',
    globals: true,
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
