// Screenshots of every screen: node scripts/shots.mjs OUTDIR [width,width] [light|dark]. Starts its own mock.
import { chromium } from '@playwright/test';
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
const [out, widths = '360,1280', scheme = 'light', only = ''] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const port = 8800 + Math.floor(Math.random() * 90);
const base = `http://127.0.0.1:${port}`;
const mock = spawn('node', ['mock/server.mjs'], { env: { ...process.env, PORT: port }, stdio: 'inherit' });
await new Promise((r) => setTimeout(r, 700));
let filled;
const steer = (o) => fetch(`${base}/mock`, { method: 'POST', body: JSON.stringify(o) }).then((r) => r.json());
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
try {
  await Promise.all(widths.split(',').map(async (w) => {
    const context = await browser.newContext({ viewport: { width: +w, height: +w < 700 ? 760 : 860 }, colorScheme: scheme, serviceWorkers: 'block', deviceScaleFactor: +w < 700 ? 2 : 1, locale: 'en-IN', timezoneId: 'Asia/Kolkata' });
    const page = await context.newPage();
    page.on('pageerror', (e) => console.log(w, 'ERROR', e.message));
    page.on('console', (m) => { if (m.type() === 'error' && !/401/.test(m.text())) console.log(w, m.text()); });
    const shot = async (name) => {
      if (only && !name.includes(only)) return;
      await page.waitForTimeout(350);
      const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      if (wide > 0) console.log(w, name, 'SCROLLS SIDEWAYS', wide);
      await page.screenshot({ path: `${out}/${name}-${w}-${scheme}.png` });
    };
    await page.goto(base);
    await shot('signin');
    await page.fill('input[type=password]', 'likho');
    await page.click('form button');
    await page.waitForSelector('.day, .first');
    if (!only || 'first'.includes(only)) await shot('first');
    await steerOnce();
    await page.reload(); await page.waitForSelector('.day');
    await shot('list');
    await page.goto(`${base}/send`);
    await page.setInputFiles('input[type=file]', [{ name: 'PTT-20261228-WA0021.opus', mimeType: 'audio/ogg', buffer: Buffer.from('a' + w + scheme) }, { name: 'PTT-20261228-WA0022.opus', mimeType: 'audio/ogg', buffer: Buffer.from('b' + w + scheme) }]);
    await page.waitForSelector('.phone-item');
    await shot('send');
    await page.getByRole('button', { name: /^Send/ }).click();
    await page.getByRole('heading', { name: /Received/ }).waitFor();
    await shot('receipt');
    const ids = Object.fromEntries((await steer({})).notes.map((n) => [n.filename, n.id]));
    for (const [name, file] of [['note-preview', 'WA0008'], ['note-versions', 'A very'], ['note-failed', 'WA0006'], ['note-fallback', 'WA0004'], ['note-writing', 'WA0009'], ['note-long', 'lecture']]) {
      const key = Object.keys(ids).find((k) => k.includes(file) && !k.includes('202611'));
      await page.goto(`${base}/n/${ids[key]}`); await page.waitForSelector('.note-head'); await shot(name);
      if (name === 'note-versions') {
        await page.getByRole('button', { name: /Compare with/ }).click(); await shot('note-compare');
        await page.getByRole('button', { name: 'Stop comparing' }).click();
        await page.getByRole('button', { name: 'More' }).click(); await shot('note-more');
        await page.keyboard.press('Escape');
        await page.getByRole('button', { name: 'Write it again' }).click(); await shot('note-again');
        await page.keyboard.press('Escape');
        await page.getByRole('button', { name: 'Edit text' }).click(); await shot('note-edit');
      }
    }
    await page.goto(`${base}/settings`); await page.waitForSelector('.hanging'); await shot('settings');
    await context.close();
  }));
} finally { await browser.close(); mock.kill(); }

function steerOnce() { return filled ??= new Promise((r) => setTimeout(r, 1500)).then(() => steer({ gallery: true, fill: 30 })); }
