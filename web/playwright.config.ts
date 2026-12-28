import { defineConfig } from '@playwright/test';

const phone = { isMobile: true, hasTouch: true, deviceScaleFactor: 2 };
export default defineConfig({
  testDir: 'tests',
  timeout: 30_000,
  expect: { timeout: 6_000 },
  workers: Number(process.env.WORKERS ?? 2),
  fullyParallel: true,
  reporter: 'line',
  use: {
    locale: 'en-IN',
    timezoneId: 'Asia/Kolkata',
    screenshot: 'only-on-failure',
    permissions: ['clipboard-read', 'clipboard-write', 'microphone', 'notifications'],
    launchOptions: {
      // A server has no desktop to show notifications. Without this, Chromium waits 25 seconds for one.
      env: { ...process.env as Record<string, string>, DBUS_SESSION_BUS_ADDRESS: 'disabled:' },
      executablePath: process.env.CHROMIUM || undefined,
      args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream', '--autoplay-policy=no-user-gesture-required'],
    },
  },
  projects: [
    { name: '360', use: { viewport: { width: 360, height: 740 }, ...phone } },
    { name: '390', use: { viewport: { width: 390, height: 844 }, ...phone } },
    { name: '768', use: { viewport: { width: 768, height: 1024 }, ...phone } },
    { name: '1280', use: { viewport: { width: 1280, height: 800 } } },
  ],
});
