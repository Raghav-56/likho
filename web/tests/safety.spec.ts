// What must never be lost, and what must not stay behind.
import type { Page } from '@playwright/test';
import { expect, test, type Likho } from './fixture';

const keysOf = (page: Page, store: string) => page.evaluate((name) => new Promise<string[]>((resolve) => {
  const open = indexedDB.open('likho');
  open.onsuccess = () => {
    const all = open.result.transaction(name).objectStore(name).getAllKeys();
    all.onsuccess = () => { open.result.close(); resolve(all.result.map(String)); };
  };
}), store);
const cacheKeys = (page: Page) => keysOf(page, 'cache');
/** What a browser does when the person switches to another app, and back. */
const becomes = (page: Page, state: 'hidden' | 'visible') => page.evaluate((s) => {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => s });
  document.dispatchEvent(new Event('visibilitychange', { bubbles: true }));
}, state);
const edit = async (page: Page, text: string) => {
  await page.getByRole('button', { name: 'Edit text' }).click();
  await page.getByLabel('Transcript').fill(text);
};
const remove = async (likho: Likho, page: Page, part: string) => {
  await likho.open(part);
  const direct = page.getByRole('button', { name: 'Delete', exact: true }); // while there is no text yet
  const more = page.getByRole('button', { name: 'More' });
  await direct.or(more).click();
  if (await more.isVisible()) await page.getByRole('button', { name: 'Delete note' }).click();
};
const toEnd = (page: Page) => page.evaluate(() => (document.querySelector('.side-list') ?? document.documentElement).scrollTo(0, 1e7));

test('a recording survives a full phone', async ({ likho, page }) => {
  await page.addInitScript(() => {
    const put = IDBObjectStore.prototype.put;
    IDBObjectStore.prototype.put = function (...args: Parameters<typeof put>) {
      if (this.name === 'outbox' && localStorage.getItem('full')) throw new DOMException('Full', 'QuotaExceededError');
      return put.apply(this, args);
    };
  });
  await likho.signIn();
  await page.goto(`${likho.url}/send?record=1`);
  await expect(page.getByRole('timer')).toHaveText('0:02');
  await page.evaluate(() => localStorage.setItem('full', '1'));
  await page.getByRole('button', { name: 'Stop and keep' }).click();
  await expect(page.getByRole('timer')).toHaveCount(0);
  expect(await keysOf(page, 'chunks')).not.toEqual([]);
  await expect(page.getByText(/recording is safe/)).toBeVisible();
  await page.goto(`${likho.url}/send`); // still full, so the recovery at opening fails as well
  await expect(page.getByText(/recording is safe/)).toBeVisible();
  await page.evaluate(() => localStorage.removeItem('full'));
  await becomes(page, 'visible');
  await expect(likho.heading('Send 1 voice note')).toBeVisible();
});

test('typing while an earlier save is still going keeps the newest text', async ({ likho, page }) => {
  await likho.mock({ fill: 1, set: { edits: [{ match: 'first', delay: 2500 }] } });
  await likho.signIn();
  await likho.open('WA0000');
  await edit(page, 'first');
  await page.waitForTimeout(1000);
  await page.getByLabel('Transcript').fill('second');
  await page.waitForTimeout(3500);
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  expect((await likho.mock()).notes[0].edited).toEqual(['second']);
});

test('a save that succeeds does not remove the draft of a later one that fails', async ({ likho, page }) => {
  await likho.mock({ fill: 1, set: { edits: [{ match: 'first', delay: 2500 }, { match: 'second', delay: 2500, fail: true }] } });
  await likho.signIn();
  await likho.open('WA0000');
  await edit(page, 'first');
  await page.waitForTimeout(1000);
  await page.getByLabel('Transcript').fill('second');
  await expect(page.getByText(/^Kept on this/)).toBeVisible({ timeout: 9000 });
  await page.reload();
  await likho.mock({ set: { edits: [] } });
  await expect.poll(async () => (await likho.mock()).notes[0].edited, { timeout: 13_000 }).toEqual(['second']);
});

test('sending a kept draft does not remove what is typed meanwhile', async ({ likho, page }) => {
  await likho.mock({ fill: 1, set: { edits: [{ match: 'old draft', fail: true }] } });
  await likho.signIn();
  await likho.open('WA0000');
  await edit(page, 'old draft');
  await expect(page.getByText(/^Kept on this/)).toBeVisible();
  await likho.mock({ set: { edits: [{ match: 'old draft', delay: 3000 }, { match: 'newer', fail: true }] } });
  await page.reload();
  await page.waitForTimeout(500);
  await edit(page, 'newer');
  await page.waitForTimeout(4500);
  await page.reload();
  await likho.mock({ set: { edits: [] } });
  await expect.poll(async () => (await likho.mock()).notes[0].edited, { timeout: 13_000 }).toEqual(['newer']);
});

test('a session ended elsewhere removes saved text here, in every tab', async ({ likho, page, context }) => {
  await likho.mock({ fill: 3 });
  await likho.signIn();
  await likho.pick(likho.files('unsent.opus'));
  await page.goto(likho.url);
  const second = await context.newPage();
  await second.goto(likho.url);
  await expect(second.locator('.row')).toHaveCount(3);
  await expect.poll(() => cacheKeys(page)).toContain('notes');
  await likho.mock({ expire: true });
  await expect(page.getByLabel('Password')).toBeVisible({ timeout: 12_000 });
  await expect(second.getByLabel('Password')).toBeVisible();
  await page.waitForTimeout(2000); // longer than the delay before notes are saved
  expect(await cacheKeys(page)).not.toContain('notes');
  await likho.mock({ set: { down: true } });
  await page.reload();
  await expect(page.getByLabel('Password')).toBeVisible();
  await expect(page.getByText(/1 voice note is safe/)).toBeVisible();
  await expect(page.locator('.row')).toHaveCount(0);
  await likho.mock({ set: { down: false } });
  await page.getByLabel('Password').fill('likho');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.locator('.row')).toHaveCount(3);
  await expect(second.locator('.row')).toHaveCount(3);
  await expect.poll(() => cacheKeys(page)).toContain('notes');
});

test('signing out keeps an edit that could not be saved, and says so', async ({ likho, page }) => {
  await likho.mock({ fill: 1, set: { edits: [{ match: 'mine', fail: true }] } });
  await likho.signIn();
  await likho.open('WA0000');
  await edit(page, 'mine');
  await expect(page.getByText(/^Kept on this/)).toBeVisible();
  await page.goto(`${likho.url}/settings`);
  await page.getByRole('button', { name: 'This browser' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByLabel('Password')).toBeVisible();
  await expect(page.getByText(/1 edit is not saved yet/)).toBeVisible();
  await likho.mock({ set: { edits: [] } });
  await page.getByLabel('Password').fill('likho');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect.poll(async () => (await likho.mock()).notes[0].edited).toEqual(['mine']);
});

test('Undo is offered only while it works', async ({ likho, page }) => {
  await likho.mock({ fill: 2 });
  await likho.signIn();
  await remove(likho, page, 'WA0000');
  await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible();
  await becomes(page, 'hidden');
  await expect.poll(async () => (await likho.mock()).notes.length).toBe(1);
  await expect(page.getByRole('button', { name: 'Undo' })).toHaveCount(0);
});

test('another tab does not finish a delete that can still be undone', async ({ likho, page, context }) => {
  await likho.mock({ fill: 2 });
  await likho.signIn();
  const second = await context.newPage();
  await second.goto(likho.url);
  await expect(second.locator('.row')).toHaveCount(2);
  await remove(likho, page, 'WA0000');
  await becomes(second, 'visible');
  await second.waitForTimeout(1000);
  expect((await likho.mock()).notes).toHaveLength(2);
  await expect(second.locator('.row')).toHaveCount(1);
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(page.locator('.row')).toHaveCount(2);
  await expect(second.locator('.row')).toHaveCount(2);
});

test('sending the same audio again cancels its delete', async ({ likho, page }) => {
  await likho.signIn();
  const files = likho.files('twice.opus');
  await likho.pick(files);
  await likho.sendButton.click();
  await expect(likho.heading('Received 1 voice note')).toBeVisible();
  await page.waitForTimeout(2000);
  await remove(likho, page, 'twice');
  await page.locator('input[type=file]').first().setInputFiles(files);
  await likho.sendButton.click();
  await expect(likho.heading('Already received')).toBeVisible();
  await becomes(page, 'hidden');
  await page.waitForTimeout(1000);
  expect((await likho.mock()).notes).toHaveLength(1);
  await expect(page.getByRole('button', { name: 'Undo' })).toHaveCount(0);
  await page.goto(likho.url);
  await expect(page.locator('.row')).toHaveCount(1);
});

test('sending again cancels a delete that never reached the server', async ({ likho, page }) => {
  await likho.signIn();
  const files = likho.files('twice.opus');
  await likho.pick(files);
  await likho.sendButton.click();
  await expect(likho.heading('Received 1 voice note')).toBeVisible();
  await page.waitForTimeout(2000);
  await remove(likho, page, 'twice');
  await likho.mock({ set: { noDelete: true } });
  await becomes(page, 'hidden');
  await page.waitForTimeout(500);
  await page.locator('input[type=file]').first().setInputFiles(files);
  await likho.sendButton.click();
  await expect(likho.heading('Already received')).toBeVisible();
  await likho.mock({ set: { noDelete: false } });
  await becomes(page, 'visible'); // tries unfinished deletes again
  await page.waitForTimeout(1500);
  expect((await likho.mock()).notes).toHaveLength(1);
  await page.goto(likho.url);
  await expect(page.locator('.row')).toHaveCount(1);
});

test('scrolling after a search skips no notes', async ({ likho, page }) => {
  await likho.mock({ fill: 220 });
  await likho.signIn();
  await expect(page.locator('.row').first()).toBeVisible();
  await page.getByLabel('Search notes').fill('dinner without me');
  await expect(page.locator('.snippet').first()).toContainText('dinner without me');
  await expect.poll(() => page.locator('.row').count()).toBeGreaterThan(40);
  await page.getByLabel('Search notes').fill('');
  await expect.poll(async () => { await toEnd(page); return page.locator('.row').count(); }, { intervals: [80], timeout: 12_000 }).toBe(220);
});

test('many changes at once also reach older notes', async ({ likho, page }) => {
  await likho.mock({ fill: 120 });
  await likho.signIn();
  await expect.poll(async () => { await toEnd(page); return page.locator('.row').count(); }, { intervals: [80] }).toBe(120);
  await likho.mock({ touch: [0, 1, 2, 3, 4, 5, 6, 7, 110].map((i) => [i, `changed ${i}`]) });
  await expect(page.locator('.row').filter({ hasText: 'changed 110' })).toHaveCount(1);
  // A new stream does not say what changed before it opened.
  await likho.mock({ set: { down: true }, drop: true });
  await likho.mock({ touch: [[111, 'changed meanwhile']] });
  await likho.mock({ set: { down: false } });
  await becomes(page, 'visible');
  await expect(page.locator('.row').filter({ hasText: 'changed meanwhile' })).toHaveCount(1, { timeout: 12_000 });
});

test('Copy takes the original while the original is on screen', async ({ likho, page }) => {
  await likho.mock({ fill: 1, touch: [[0, 'my edit']] });
  await likho.signIn();
  await likho.open('WA0000');
  await expect(page.locator('.text')).toHaveText('my edit');
  await page.getByRole('button', { name: 'Show the original' }).click();
  await page.getByRole('button', { name: 'Copy text' }).click();
  await expect(page.getByText('Copied')).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain('अरे सुनो');
  await page.getByRole('button', { name: 'Show your edit' }).click();
  await page.getByRole('button', { name: 'Copy text' }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('my edit');
});

test('notifications are registered again after signing in again', async ({ likho, page }) => {
  await page.addInitScript(() => {
    PushManager.prototype.getSubscription = async () => (localStorage.getItem('on') ? {
      endpoint: 'https://push.test/1', options: {}, toJSON: () => ({ endpoint: 'https://push.test/1' }),
    } as unknown as PushSubscription : null);
  });
  await likho.signIn();
  expect((await likho.mock()).pushes).toEqual([]); // never turned on, so nothing to register
  await page.evaluate(() => localStorage.setItem('on', '1'));
  await likho.mock({ expire: true });
  await expect(page.getByLabel('Password')).toBeVisible({ timeout: 12_000 });
  await page.getByLabel('Password').fill('likho');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect.poll(async () => (await likho.mock()).pushes).toEqual([['POST', { endpoint: 'https://push.test/1' }]]);
});
