// Draws the app icons from the bundled font. Run after changing the mark: node scripts/icons.mjs
import { chromium } from '@playwright/test';
import { readFileSync } from 'node:fs';
const font = readFileSync('node_modules/@fontsource-variable/anek-devanagari/files/anek-devanagari-devanagari-wght-normal.woff2').toString('base64');
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
const page = await browser.newPage();
const draw = async (name, size, { scale = 0.62, bg = '#1c4e8c', fg = '#fff', clear = false } = {}) => {
  await page.setViewportSize({ width: size, height: size });
  await page.setContent(`<style>@font-face{font-family:A;font-weight:100 800;src:url(data:font/woff2;base64,${font})}
    body{margin:0;background:${clear ? 'transparent' : bg}}canvas{display:block}</style><canvas width=${size} height=${size}></canvas>`);
  await page.evaluate(async ({ size, scale, fg }) => {
    await document.fonts.load('700 100px A', 'लि');
    const c = document.querySelector('canvas').getContext('2d');
    c.fillStyle = fg;
    c.font = `700 ${size * scale}px A`;
    const m = c.measureText('लि');
    // The headline runs from edge to edge and the letter hangs from it.
    const probe = document.createElement('canvas'); probe.width = probe.height = size;
    const x = (size - (m.actualBoundingBoxRight + m.actualBoundingBoxLeft)) / 2 + m.actualBoundingBoxLeft;
    const h = m.actualBoundingBoxAscent + m.actualBoundingBoxDescent;
    const y = (size - h) / 2 + m.actualBoundingBoxAscent;
    c.fillText('लि', x, y);
    // Find the headline: the widest inked row.
    const px = c.getImageData(0, 0, size, size).data;
    const rows = [...Array(size)].map((_, r) => { let n = 0; for (let i = 0; i < size; i++) n += px[(r * size + i) * 4 + 3] > 128; return n; });
    const max = Math.max(...rows);
    const top = rows.findIndex((n) => n > max * 0.9);
    let bottom = top; while (rows[bottom + 1] > max * 0.9) bottom++;
    c.fillRect(0, top, size, bottom - top + 1);
  }, { size, scale, fg });
  await page.screenshot({ path: `public/${name}.png`, omitBackground: clear });
};
await draw('icon-192', 192);
await draw('icon-512', 512);
await draw('icon-maskable', 512, { scale: 0.46 });
await draw('badge', 96, { clear: true, scale: 0.8 });
await browser.close();
