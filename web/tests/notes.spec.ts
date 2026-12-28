import { expect, test } from './fixture';

test('refuses a wrong password in words', async ({ likho, page }) => {
  await page.goto(likho.url);
  await page.getByLabel('Password').fill('nope');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('alert')).toHaveText('That password is not right.');
  await page.getByLabel('Password').fill('slow down');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('alert')).toHaveText('Too many tries. Wait 2 minutes, then try again.');
});

test('shows an honest status for every state', async ({ likho, page }) => {
  await likho.mock({ gallery: true });
  await likho.signIn();
  const row = (part: string) => page.locator('.row', { hasText: part });
  await expect(row('WA0011')).toContainText('Number 3 in line');
  await expect(row('WA0010')).toContainText('Reading the audio');
  await expect(row('WA0009')).toContainText('Writing, 40% done');
  await expect(row('Quick preview')).toContainText('Waiting for a GPU, which starts by');
  await expect(row('WA0007')).toContainText('Late, was due at');
  await expect(row('WA0006')).toContainText("Couldn't write this");
  await expect(row('WA0006')).toContainText('could not be decoded');
  await expect(row('WA0005')).toContainText('Cancelled');
  await expect(row('मम्मी')).toContainText('Fallback');
  await likho.mock({ set: { worker: false } });
  await page.reload();
  await expect(page.locator('.warn')).toContainText("Likho's worker isn't running.");
  await expect(row('WA0011')).toContainText('Saved, not started');
});

test('updates live, and by polling when the stream is down', async ({ likho, page }) => {
  await likho.signIn();
  await likho.pick(likho.files('live.opus'));
  await likho.sendButton.click();
  await expect(likho.heading('Received 1 voice note')).toBeVisible();
  await page.getByRole('link', { name: 'See all notes' }).click();
  await likho.mock({ tick: true });
  await expect(page.locator('.row')).toContainText('Writing, 25% done');
  await page.route('**/api/events', (r) => r.fulfill({ status: 503 }));
  await page.reload();
  await expect(page.locator('.row')).toContainText('Writing, 25% done');
  await likho.mock({ tick: true });
  await expect(page.locator('.row')).toContainText('Writing, 50% done', { timeout: 13_000 });
});

test('a note opened directly follows its own progress', async ({ likho, page }) => {
  await likho.mock({ gallery: true });
  await likho.signIn();
  await likho.open('WA0011');
  await expect(page.locator('.run')).toContainText('Number 3 in line');
  await page.waitForTimeout(800);
  await likho.mock({ tick: true });
  await expect(page.locator('.run')).toContainText('Writing, 25% done');
});

test('copies, edits, and restores', async ({ likho, page }) => {
  await likho.mock({ fill: 2 });
  await likho.signIn();
  await likho.open('WA0000');
  await page.getByRole('button', { name: 'Copy text' }).click();
  await expect(page.getByText('Copied')).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain('meeting का time change');
  await page.getByRole('button', { name: 'Edit text' }).click();
  await page.getByLabel('Transcript').fill('नई line one');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Done' }).click();
  await page.reload();
  await expect(page.locator('.text')).toHaveText('नई line one');
  await page.getByRole('button', { name: 'Show the original' }).click();
  await page.getByRole('button', { name: 'Restore the original' }).click();
  await expect(page.locator('.text')).toContainText('अरे सुनो');
  await expect(page.getByText('Edited by you.')).toBeHidden();
});

test('keeps an edit made while offline', async ({ likho, page }) => {
  await likho.mock({ fill: 1 });
  await likho.signIn();
  await likho.open('WA0000');
  await page.getByRole('button', { name: 'Edit text' }).click();
  await likho.mock({ set: { down: true } });
  await page.getByLabel('Transcript').fill('typed in a tunnel');
  await expect(page.getByText(/^Kept on this/)).toBeVisible();
  await page.reload();
  await likho.mock({ set: { down: false } });
  await expect(page.locator('.text')).toHaveText('typed in a tunnel', { timeout: 13_000 });
});

test('plays from the tapped line', async ({ likho, page }) => {
  await likho.mock({ fill: 1 });
  await likho.signIn();
  await likho.open('WA0000');
  await page.locator('.timed span').nth(2).click();
  await expect(page.locator('.timed .now')).toHaveAttribute('data-i', '2');
  await expect(page.getByRole('button', { name: 'Pause' })).toBeVisible();
  await page.getByRole('button', { name: 'Play from 0:00' }).click();
  await expect(page.locator('.timed .now')).toHaveAttribute('data-i', '0');
});

test('compares two versions', async ({ likho, page }) => {
  await likho.mock({ gallery: true });
  await likho.signIn();
  await likho.open('A very long');
  await page.getByRole('button', { name: /^Compare with Quick/ }).click();
  await expect(page.locator('.compare mark')).toHaveText(['तीन', 'ढाई']);
});

test('changes urgency, cancels, and starts again', async ({ likho, page }) => {
  await likho.mock({ gallery: true });
  await likho.signIn();
  const { id } = await likho.open('WA0008');
  const runs = async () => (await likho.mock()).notes.find((n) => n.id === id)!.runs;
  await page.getByLabel('When do you need it?').selectOption('now');
  await expect.poll(async () => (await runs())[1][1]).toBe('now');
  await page.getByRole('button', { name: 'Cancel' }).click();
  await expect.poll(async () => (await runs())[1][4]).toBe('cancelled');
  await page.getByRole('button', { name: 'Start again' }).click();
  await expect.poll(async () => (await runs()).length).toBe(3);
  await expect(page.locator('.warn')).toContainText('Quick preview.');
});

test('switches the letters in place, and back', async ({ likho, page }) => {
  await likho.mock({ fill: 1 });
  await likho.signIn();
  await likho.open('WA0000');
  const roman = page.getByRole('radio', { name: 'Roman', exact: true });
  const devanagari = page.getByRole('radio', { name: 'देवनागरी', exact: true });
  await devanagari.focus();
  await page.keyboard.press('ArrowRight');
  await expect(page.locator('.text')).toContainText('Are suno, kal ki meeting');
  await expect(roman).toBeFocused();
  await expect(page.locator('.run')).toHaveCount(0);
  await devanagari.check();
  await expect(page.locator('.text')).toContainText('अरे सुनो');
  expect((await likho.mock()).notes[0].runs).toHaveLength(1);
  await likho.mock({ set: { down: true } });
  await page.locator('label', { has: roman }).click();
  await expect(devanagari).toBeChecked(); // nothing changed, so the switch says so
  await expect(page.locator('.text')).toContainText('अरे सुनो');
});

test('a preview switched to Roman is replaced by Best in Roman', async ({ likho, page }) => {
  await likho.mock({ gallery: true });
  await likho.signIn();
  const { id } = await likho.open('WA0008');
  await expect(page.locator('.warn')).toContainText('Quick preview.');
  await page.getByRole('radio', { name: 'Roman', exact: true }).check();
  await expect(page.locator('.text')).toContainText('Are suno');
  await expect(page.locator('.warn')).toContainText('Quick preview.');
  const best = async () => (await likho.mock({ tick: true })).notes.find((n) => n.id === id)!.runs[1];
  await expect.poll(best).toEqual(['best', 'hour', 'auto', 'roman', 'done']);
  await expect(page.locator('.warn')).toHaveCount(0);
  await expect(page.locator('.text')).toContainText('Are suno');
  await expect(page.getByRole('radio', { name: 'Best, Roman' })).toBeChecked();
});

test('switches a fallback', async ({ likho, page }) => {
  await likho.mock({ gallery: true });
  await likho.signIn();
  await likho.open('WA0004');
  await page.getByRole('radio', { name: 'Roman', exact: true }).check();
  await expect(page.locator('.text')).not.toContainText(/[\u0900-\u097f]/);
  await expect(page.locator('.warn')).toContainText('Fallback.');
});

test('switching letters after a hand edit keeps the edit', async ({ likho, page }) => {
  await likho.mock({ fill: 1 });
  await likho.signIn();
  await likho.open('WA0000');
  await page.getByRole('button', { name: 'Edit text' }).click();
  await page.getByLabel('Transcript').fill('मेरा अपना text');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Done' }).click();
  await page.getByRole('radio', { name: 'Roman', exact: true }).check();
  await expect(page.locator('.text')).toContainText('Are suno');
  await expect(page.getByText(/The edited text is still under Versions/)).toBeVisible();
  await page.getByRole('radio', { name: 'Quick, देवनागरी' }).check();
  await expect(page.locator('.text')).toHaveText('मेरा अपना text');
});

test('offers Quick and Best, and still names a Better version', async ({ likho, page }) => {
  await likho.mock({ fill: 1, set: { settings: { language: 'auto', script: 'auto', quality: 'better', urgency: 'hour' } } });
  await likho.signIn();
  await page.goto(`${likho.url}/send`);
  await expect(page.getByRole('radio', { name: 'Quick' })).toBeChecked();
  await expect(page.getByRole('radio', { name: 'Better' })).toHaveCount(0);
  await expect(page.getByText('Runs on your own server. Ready first.')).toBeVisible();
  const { id } = (await likho.mock()).notes[0];
  await page.evaluate((note) => fetch(`/api/notes/${note}/rerun`, { method: 'POST', body: JSON.stringify({ quality: 'better' }) }), id);
  await page.goto(`${likho.url}/n/${id}`);
  await expect(page.getByRole('region', { name: 'Better version' })).toBeVisible();
});

test('says lengths in words in the list', async ({ likho, page }) => {
  await likho.mock({ gallery: true });
  await likho.signIn();
  await expect(page.locator('.row').filter({ hasText: 'WA0011' })).toContainText('1 min 15 s');
  await expect(page.locator('.row').filter({ hasText: '2 h 54 min' })).toHaveCount(1);
});

test('runs again with other choices from a sheet, by keyboard', async ({ likho, page }) => {
  await likho.mock({ fill: 1 });
  await likho.signIn();
  await likho.open('WA0000');
  const button = page.getByRole('button', { name: 'Write it again' });
  await button.focus();
  await page.keyboard.press('Enter');
  const sheet = page.getByRole('dialog');
  await expect(sheet).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(sheet).toBeHidden();
  await expect(button).toBeFocused();
  await page.keyboard.press('Enter');
  await sheet.getByRole('radio', { name: 'Quick' }).focus();
  await page.keyboard.press('ArrowRight');
  await sheet.getByRole('button', { name: 'Write it again' }).click();
  await expect.poll(async () => (await likho.mock()).notes[0].runs.at(-1)![0]).toBe('best');
});

test('undoes a delete, and otherwise deletes', async ({ likho, page }) => {
  await likho.mock({ fill: 2 });
  await likho.signIn();
  const remove = async () => {
    await likho.open('WA0000');
    await page.getByRole('button', { name: 'More' }).click();
    await page.getByRole('button', { name: 'Delete note' }).click();
    await expect(page.locator('.row')).toHaveCount(1);
  };
  await remove();
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(page.locator('.row')).toHaveCount(2);
  await remove();
  await page.goto('about:blank');
  await page.goto(likho.url); // whatever the closing page could not send is sent at the next opening
  await expect.poll(async () => (await likho.mock()).notes.length).toBe(1);
  await expect(page.locator('.row')).toHaveCount(1);
});

test('opens recent text with no connection', async ({ likho, page }) => {
  await likho.mock({ fill: 60 });
  await likho.signIn();
  await expect(page.locator('.row')).not.toHaveCount(0);
  await page.waitForTimeout(3000);
  await likho.mock({ set: { down: true } });
  await page.reload();
  await expect(page.getByText("Likho can't be reached")).toBeVisible();
  await page.locator('.row').nth(3).click();
  await expect(page.locator('.text')).toContainText('pull request');
  await page.getByRole('button', { name: 'Copy text' }).click();
  await expect(page.getByText('Copied')).toBeVisible();
});

test('stays quick with 2,000 notes and very long text', async ({ likho, page }) => {
  await likho.mock({ fill: 2000, gallery: true });
  await likho.signIn();
  const scroller = page.locator('.side-list').or(page.locator('html')).first();
  await expect(page.locator('.row').first()).toBeVisible();
  await expect.poll(async () => {
    await scroller.evaluate((e) => (document.querySelector('.side-list') ?? e).scrollTo(0, 1e7));
    return page.locator('.row').count();
  }, { timeout: 25_000, intervals: [60] }).toBeGreaterThan(2000);
  const ms = await page.evaluate(async () => {
    const box = document.querySelector<HTMLInputElement>('.search input')!;
    const start = performance.now();
    box.value = 'x';
    box.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((r) => requestAnimationFrame(() => setTimeout(r)));
    return performance.now() - start;
  });
  expect(ms, 'time to draw one keystroke').toBeLessThan(200);
  await page.getByLabel('Search notes').fill('pull request');
  await expect(page.locator('.snippet').first()).toContainText('pull request');
  await page.getByLabel('Search notes').fill('zzzz');
  await expect(page.getByText('No note has “zzzz”')).toBeVisible();
  const started = Date.now();
  await likho.open('lecture');
  await expect(page.locator('.timed p').first()).toBeVisible();
  expect(Date.now() - started, 'time to open a three-hour note').toBeLessThan(4000);
});

test('asks about notifications after the first send, and a tap opens the note', async ({ likho, page, context }) => {
  await likho.mock({ fill: 1 });
  await likho.signIn();
  // The test browser has no push service, so only the browser's own subscribe call is replaced.
  await page.addInitScript(() => {
    let on: unknown = null;
    PushManager.prototype.getSubscription = async () => on as PushSubscription;
    PushManager.prototype.subscribe = async () => (on = {
      endpoint: 'https://push.test/1', options: {}, toJSON: () => ({ endpoint: 'https://push.test/1' }), unsubscribe: async () => true,
    }) as unknown as PushSubscription;
  });
  await page.reload();
  await expect(page.getByRole('button', { name: 'Notify me' })).toHaveCount(0);
  await likho.pick(likho.files('n.opus'));
  await likho.sendButton.click();
  await page.getByRole('button', { name: 'Notify me' }).click();
  await expect(page.getByText('Notifications are on')).toBeVisible();
  const { pushes, notes } = await likho.mock();
  expect(pushes).toEqual([['POST', { endpoint: 'https://push.test/1' }]]);
  const worker = context.serviceWorkers()[0];
  const cdp = await context.newCDPSession(page);
  const registered = new Promise<string>((resolve) => cdp.on('ServiceWorker.workerRegistrationUpdated', (e) => {
    if (e.registrations[0]) resolve(e.registrations[0].registrationId);
  }));
  await cdp.send('ServiceWorker.enable');
  const registrationId = await registered;
  const push = (run_id: string, status: string) => cdp.send('ServiceWorker.deliverPushMessage', {
    origin: likho.url, registrationId, data: JSON.stringify({ note_id: notes[0].id, run_id, filename: 'n.opus', status }),
  });
  const visible = () => worker.evaluate(async () => {
    const list = await (self as unknown as ServiceWorkerGlobalScope).registration.getNotifications();
    return list.map((n) => [n.title, n.body, n.tag]);
  });
  await push('run-1', 'done');
  await expect.poll(visible).toEqual([['Your text is ready', 'n.opus', 'run-1']]);
  await worker.evaluate(async () => {
    const scope = self as unknown as ServiceWorkerGlobalScope;
    const [notification] = await scope.registration.getNotifications();
    scope.dispatchEvent(new NotificationEvent('notificationclick', { notification }));
  });
  await expect.poll(visible).toEqual([]);
  // The same run delivered again stays silent. A different one shows.
  await push('run-1', 'done');
  await push('run-2', 'failed');
  await expect.poll(visible).toEqual([['A voice note could not be written', 'n.opus', 'run-2']]);
  await expect(page).toHaveURL(new RegExp(`/n/${notes[0].id}$`));
});

test('saves the usual choices and signs out everywhere, keeping unsent audio', async ({ likho, page }) => {
  await likho.mock({ fill: 1 });
  await likho.signIn();
  await likho.pick(likho.files('unsent.opus'));
  await page.getByRole('link', { name: 'Settings' }).click();
  await page.getByRole('radio', { name: 'Best' }).check();
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'All browsers' }).click();
  await expect(page.getByRole('dialog')).toContainText('1 voice note not sent yet will stay');
  await page.getByRole('dialog').getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByText(/1 voice note is safe on this/)).toBeVisible();
  const cached = await page.evaluate(() => new Promise((resolve) => {
    const open = indexedDB.open('likho');
    open.onsuccess = () => {
      const all = open.result.transaction('cache').objectStore('cache').getAllKeys();
      all.onsuccess = () => resolve(all.result);
    };
  }));
  expect(cached).toEqual(['signed-out']);
});
