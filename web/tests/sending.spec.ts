import { expect, test } from './fixture';

test('sends with one tap and remembers the choices', async ({ likho, page }) => {
  await likho.signIn();
  await likho.pick(likho.files('one.opus', 'two.opus'));
  await page.getByRole('radio', { name: 'Now' }).check();
  await page.getByRole('radio', { name: 'Best' }).check();
  await page.getByLabel('Language').selectOption('hinglish');
  await page.getByLabel('Hindi letters').selectOption('roman');
  await expect(page.locator('.send-bar')).toContainText('Text in about 5 minutes');
  await likho.sendButton.click();
  await expect(likho.heading('Received 2 voice notes')).toBeVisible();
  const { notes } = await likho.mock();
  expect(notes).toHaveLength(2);
  expect(notes[0].runs.at(-1)).toEqual(['best', 'now', 'hinglish', 'roman', 'waiting_for_gpu']);
  await page.reload();
  await likho.pick(likho.files('three.opus'));
  await likho.sendButton.click();
  await expect(likho.heading('Received 1 voice note')).toBeVisible();
  expect((await likho.mock()).notes.at(-1)!.runs.at(-1)!.slice(0, 4)).toEqual(['best', 'now', 'hinglish', 'roman']);
});

test('receives shared files through the service worker', async ({ likho, page }) => {
  await likho.signIn();
  await likho.share('PTT-1.opus', 'PTT-2.opus');
  await expect(likho.heading('Send 2 voice notes')).toBeVisible();
  await likho.sendButton.click();
  await expect(likho.heading('Received 2 voice notes')).toBeVisible();
  expect((await likho.mock()).notes.map((n) => n.filename).sort()).toEqual(['PTT-1.opus', 'PTT-2.opus']);
  await expect(page.locator('.phone-item .sub').first()).toHaveText('Received');
});

test('says so when a share had no audio', async ({ likho, page }) => {
  await likho.signIn();
  await likho.share();
  await expect(page.getByRole('alert')).toContainText('no audio');
});

test('keeps a shared note when the session has ended, and sends it after signing in', async ({ likho, page }) => {
  await likho.signIn();
  await likho.mock({ expire: true });
  await likho.share('late.opus');
  await expect(page.getByText(/1 voice note is safe on this/)).toBeVisible();
  await page.getByLabel('Password').fill('likho');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(likho.heading('Send 1 voice note')).toBeVisible();
  await likho.sendButton.click();
  await expect(likho.heading('Received 1 voice note')).toBeVisible();
});

test('a session that ends during an upload loses nothing', async ({ likho, page }) => {
  await likho.signIn();
  await likho.pick(likho.files('a.opus', 'b.opus', 'c.opus'));
  await likho.mock({ expire: true });
  await likho.sendButton.click();
  await expect(page.getByText(/3 voice notes are safe on this/)).toBeVisible();
  await page.getByLabel('Password').fill('likho');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(likho.heading('Received 3 voice notes')).toBeVisible();
  expect((await likho.mock()).notes).toHaveLength(3);
});

test('waits offline, survives a reload, and sends when back', async ({ likho, page, context }) => {
  await likho.signIn();
  await likho.mock({ set: { down: true } });
  await context.setOffline(true);
  await likho.pick(likho.files('metro.opus'));
  await likho.sendButton.click();
  await expect(likho.heading(/^Saved on this/)).toBeVisible();
  await page.goto(likho.url);
  await expect(page.getByText(/1 voice note on this/)).toBeVisible();
  await expect(page.getByText("Likho can't be reached")).toBeVisible();
  await likho.mock({ set: { down: false } });
  await context.setOffline(false);
  await expect(page.getByText(/1 voice note on this/)).toBeHidden({ timeout: 15_000 });
  await expect(page.locator('.row')).toHaveCount(1);
  expect((await likho.mock()).notes.map((n) => n.filename)).toEqual(['metro.opus']);
});

test('sends fifty files and reports the bad one', async ({ likho, page }) => {
  await likho.signIn();
  await likho.mock({ set: { bad: 'n23' } });
  const names = Array.from({ length: 50 }, (_, i) => `n${i}.opus`);
  await likho.pick(likho.files(...names));
  await likho.sendButton.click();
  await expect(likho.heading('Received 49 voice notes')).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('.pane .phone-item.failed, main:not(.wide) .phone-item.failed')).toContainText('This file is not audio.');
  const state = await likho.mock();
  expect(state.notes).toHaveLength(49);
  expect(state.uploads).toBe(50);
});

test('refuses an empty file before sending', async ({ likho, page }) => {
  await likho.signIn();
  await page.locator('input[type=file]').first().setInputFiles([{ name: 'empty.opus', mimeType: 'audio/ogg', buffer: Buffer.alloc(0) }]);
  await expect(page.getByText('This file is empty.').first()).toBeVisible();
  await expect(likho.sendButton).toBeDisabled();
});

test('a lost reply is not called a duplicate, a real repeat is', async ({ likho, page }) => {
  await likho.signIn();
  const files = likho.files('same.opus');
  await likho.mock({ set: { loseReply: 1 } });
  await likho.pick(files);
  await likho.sendButton.click();
  await expect(likho.heading('Received 1 voice note')).toBeVisible({ timeout: 15_000 });
  expect((await likho.mock()).notes).toHaveLength(1);
  await page.getByRole('button', { name: 'Send more' }).click();
  await page.waitForTimeout(2000);
  await likho.pick(files);
  await likho.sendButton.click();
  await expect(likho.heading('Already received')).toBeVisible();
  await page.getByRole('button', { name: 'Write it again with these choices' }).click();
  await expect(page.locator('.note-head')).toBeVisible();
  expect((await likho.mock()).notes[0].runs).toHaveLength(2);
});

test('two quick taps on Send upload once', async ({ likho }) => {
  await likho.signIn();
  await likho.mock({ set: { uploadDelay: 400 } });
  await likho.pick(likho.files('tap.opus'));
  await likho.sendButton.dblclick();
  await expect(likho.heading('Received 1 voice note')).toBeVisible();
  expect((await likho.mock()).uploads).toBe(1);
});

test('the service worker finishes an upload after the page has gone', async ({ likho, page, context }) => {
  await likho.signIn();
  await likho.mock({ set: { down: true } });
  await likho.pick(likho.files('gone.opus'));
  await likho.sendButton.click();
  await expect(likho.heading(/^Saved on this/)).toBeVisible();
  const worker = context.serviceWorkers()[0];
  await page.goto('about:blank');
  await likho.mock({ set: { down: false } });
  await worker.evaluate(() => {
    const event = new ExtendableEvent('sync') as ExtendableEvent & { tag: string };
    Object.defineProperty(event, 'tag', { value: 'outbox' });
    self.dispatchEvent(event);
  });
  await expect.poll(async () => (await likho.mock()).notes.map((n) => n.filename)).toEqual(['gone.opus']);
});

test('records, and keeps a recording that was cut off', async ({ likho, page }) => {
  await likho.signIn();
  await page.goto(`${likho.url}/send?record=1`);
  await expect(page.getByRole('timer')).toHaveText('0:02');
  await page.getByRole('button', { name: 'Stop and keep' }).click();
  await expect(likho.heading('Send 1 voice note')).toBeVisible();
  await page.getByRole('button', { name: 'Record', exact: true }).click();
  await expect(page.getByRole('timer')).toHaveText('0:03');
  page.once('dialog', (d) => void d.accept());
  await page.goto(`${likho.url}/send`);
  await expect(likho.heading('Send 2 voice notes')).toBeVisible();
  await likho.sendButton.click();
  await expect(likho.heading('Received 2 voice notes')).toBeVisible();
});
