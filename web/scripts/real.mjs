import { chromium, expect, request } from '@playwright/test';
const { URL: base, AUDIO, WIDTH, OUT, CHROMIUM } = process.env;
const wide = +WIDTH >= 960;
const browser = await chromium.launch({ executablePath: CHROMIUM || undefined, env: { ...process.env, DBUS_SESSION_BUS_ADDRESS: 'disabled:' }, args: ['--autoplay-policy=no-user-gesture-required'] });
const context = await browser.newContext({ viewport: { width: +WIDTH, height: 800 }, isMobile: !wide, hasTouch: !wide, permissions: ['clipboard-read', 'clipboard-write'], acceptDownloads: true });
const page = await context.newPage();
page.setDefaultTimeout(12_000);
const soft = expect.configure({ timeout: 25_000 });
const odd = [];
page.on('pageerror', (e) => odd.push(`script: ${e.message}`));
page.on('response', (r) => { if (r.status() >= 400 && r.status() !== 401) odd.push(`${r.status()} ${r.request().method()} ${r.url().replace(base, '')}`); });
let bad = 0;
const step = async (name, work) => {
  try { await work(); console.log('ok  ', name); } catch (e) { bad++; console.log('FAIL', name, '\n', String(e.message).slice(0, 700)); await page.screenshot({ path: `${OUT}/fail-${bad}-${WIDTH}.png` }); }
};
const radio = (name) => page.locator('.composer, .sheet').last().getByRole('radio', { name, exact: true }).check();
const send = async (files) => {
  await page.goto(`${base}/send`);
  await page.locator('input[type=file]').first().setInputFiles(files.map((f) => `${AUDIO}/${f}`));
  await page.locator('.phone-item').first().waitFor();
};
const signIn = async (password) => { await page.getByLabel('Password').fill(password); await page.getByRole('button', { name: 'Sign in' }).click(); };

await step('wrong password, then right', async () => {
  await page.goto(base);
  await signIn('nope');
  await expect(page.getByRole('alert')).toHaveText('That password is not right.');
  await signIn('web-test-password');
  await expect(page.getByRole('heading', { name: 'Send your first voice note' })).toBeVisible();
  await page.evaluate(() => navigator.serviceWorker.ready.then(() => 1));
});
if (bad) { await browser.close(); process.exit(1); }
await step('send Quick, now; live to done', async () => {
  await send(['tone300.ogg']); await radio('Now'); await radio('Quick');
  await page.locator('.send-bar button').click();
  await expect(page.getByRole('heading', { name: 'Received 1 voice note' })).toBeVisible();
  await page.getByRole('link', { name: 'tone300.ogg' }).first().click();
  await soft(page.locator('.text')).not.toBeEmpty();
  console.log('     text:', (await page.locator('.text').innerText()).slice(0, 80));
  await page.screenshot({ path: `${OUT}/done-${WIDTH}.png` });
});
await step('copy, play from the start, export', async () => {
  await page.getByRole('button', { name: 'Copy text' }).click();
  expect((await page.evaluate(() => navigator.clipboard.readText())).length).toBeGreaterThan(0);
  await page.getByRole('button', { name: /^Play from/ }).first().click();
  await expect(page.getByRole('button', { name: 'Pause' })).toBeVisible();
  await page.getByRole('button', { name: 'More' }).click();
  for (const name of ['Download text', 'Download subtitles (SRT)', 'Download everything (JSON)']) {
    const [file] = await Promise.all([page.waitForEvent('download'), page.getByRole('link', { name }).click()]);
    console.log('     saved', file.suggestedFilename());
  }
  await page.keyboard.press('Escape');
});
await step('edit is saved and searchable', async () => {
  await page.getByRole('button', { name: 'Edit text' }).click();
  await page.getByLabel('Transcript').fill('कल की meeting पक्की है');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Done' }).click();
  await page.goto(base);
  await page.getByLabel('Search notes').fill('पक्की');
  await expect(page.locator('.row')).toHaveCount(1);
  await expect(page.locator('.snippet')).toContainText('पक्की');
});
await step('send Best, within a day: preview, urgency, cancel', async () => {
  await send(['tone500.ogg', 'tone700.ogg']); await radio('Within a day'); await radio('Best');
  await page.locator('.send-bar button').click();
  await expect(page.getByRole('heading', { name: 'Received 2 voice notes' })).toBeVisible();
  await page.screenshot({ path: `${OUT}/receipt-${WIDTH}.png` });
  await page.getByRole('link', { name: 'tone700.ogg' }).first().click();
  await soft(page.locator('.run, .text').first()).toBeVisible();
  console.log('     says:', (await page.locator('.note').innerText()).replace(/\s+/g, ' ').slice(0, 330));
  await page.screenshot({ path: `${OUT}/best-${WIDTH}.png` });
  await page.getByLabel('When do you need it?').selectOption('hour');
  await expect(page.getByText('Changed')).toBeVisible();
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Start again' })).toBeVisible();
});
await step('duplicate', async () => {
  await page.waitForTimeout(1500);
  await send(['tone300.ogg']);
  await page.locator('.send-bar button').click();
  await expect(page.getByRole('heading', { name: 'Already received' })).toBeVisible();
});
await step('run again and compare', async () => {
  await page.getByRole('link', { name: 'tone300.ogg' }).first().click();
  await page.getByRole('button', { name: 'Write it again' }).click();
  await radio('Now');
  await page.getByLabel('Language').selectOption('hi');
  await page.getByRole('dialog').getByRole('button', { name: 'Write it again' }).click();
  await soft(page.getByRole('button', { name: /^Compare with/ })).toBeVisible();
  await page.getByRole('button', { name: /^Compare with/ }).click();
  await expect(page.locator('.compare')).toBeVisible();
});
await step('other letters at once, and back', async () => {
  await page.getByRole('button', { name: 'Stop comparing' }).click();
  await expect(page.locator('.text')).toContainText('परीक्षण');
  const from = Date.now();
  await page.getByRole('radio', { name: 'Roman', exact: true }).check();
  await expect(page.locator('.text')).not.toContainText(/[\u0900-\u097f]/);
  console.log(`     ${Date.now() - from} ms:`, await page.locator('.text').innerText());
  await expect(page.locator('.run')).toHaveCount(0);
  await page.getByRole('radio', { name: 'देवनागरी', exact: true }).check();
  await expect(page.locator('.text')).toContainText('परीक्षण');
});
await step('edit, then other letters, edit still there', async () => {
  await page.getByRole('button', { name: 'Edit text' }).click();
  await page.getByLabel('Transcript').fill('मेरा edit');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Done' }).click();
  await page.getByRole('radio', { name: 'Roman', exact: true }).check();
  await expect(page.locator('.text')).toContainText('parikshan');
  await page.locator('.versions li').filter({ hasText: 'Edited' }).filter({ hasText: 'देवनागरी' }).getByRole('radio').check();
  await expect(page.locator('.text')).toHaveText('मेरा edit');
});
await step('delete', async () => {
  await page.getByRole('button', { name: 'More' }).click();
  await page.getByRole('button', { name: 'Delete note' }).click();
  const gone = page.waitForResponse((r) => r.request().method() === 'DELETE');
  expect((await gone).status()).toBe(204);
});
await step('settings and push key', async () => {
  await page.goto(`${base}/settings`);
  await page.locator('.settings').getByRole('radio', { name: 'Best' }).check();
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  const key = await page.evaluate(() => fetch('/api/push/key').then((r) => r.json()));
  expect(atob(key.key.replace(/-/g, '+').replace(/_/g, '/')).length).toBe(65);
});
await step('another browser ends every session: saved text goes here too', async () => {
  await page.goto(base);
  await expect(page.locator('.row').first()).toBeVisible();
  await page.waitForTimeout(2500); // until the list has been saved for reading offline
  const other = await request.newContext({ baseURL: base, extraHTTPHeaders: { Origin: base } });
  expect((await other.post('/api/session', { data: { password: 'web-test-password' } })).status()).toBe(204);
  expect((await other.delete('/api/session?all=true')).status()).toBe(204);
  await other.dispose();
  await expect(page.getByLabel('Password')).toBeVisible({ timeout: 25_000 });
  const saved = await page.evaluate(() => new Promise((resolve) => {
    const open = indexedDB.open('likho');
    open.onsuccess = () => {
      const keys = open.result.transaction('cache').objectStore('cache').getAllKeys();
      keys.onsuccess = () => { open.result.close(); resolve(keys.result); };
    };
  }));
  expect(saved).not.toContain('notes');
  await signIn('web-test-password');
  await expect(page.locator('.row').first()).toBeVisible();
  await page.goto(`${base}/settings`);
});
await step('sign out everywhere, share, sign in, send', async () => {
  await page.getByRole('button', { name: 'All browsers' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByLabel('Password')).toBeVisible();
  const { readFileSync } = await import('node:fs');
  await page.evaluate((data) => {
    const form = Object.assign(document.createElement('form'), { method: 'POST', action: '/share', enctype: 'multipart/form-data' });
    const input = Object.assign(document.createElement('input'), { type: 'file', name: 'files' });
    const files = new DataTransfer();
    files.items.add(new File([Uint8Array.from(data)], 'PTT-shared.opus', { type: 'audio/ogg; codecs=opus' }));
    input.files = files.files; form.append(input); document.body.append(form); form.submit();
  }, [...readFileSync(`${AUDIO}/tone900.ogg`)]);
  await expect(page.getByText(/1 voice note is safe/)).toBeVisible();
  await signIn('web-test-password');
  await page.locator('.send-bar button').click();
  await expect(page.getByRole('heading', { name: 'Received 1 voice note' })).toBeVisible();
});
console.log('unexpected:', odd.length ? odd.join('; ') : 'none');
await browser.close();
process.exit(bad ? 1 : 0);
