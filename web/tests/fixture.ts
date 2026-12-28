import { test as base, expect, type Page } from '@playwright/test';
import { spawn } from 'node:child_process';

export interface MockNote { id: string; filename: string; runs: string[][]; edited: (string | null)[] }
export interface MockState { notes: MockNote[]; uploads: number; pushes: [string, unknown][]; log: string[] }
export class Likho {
  constructor(public page: Page, public url: string) {}
  async mock(order: object = {}): Promise<MockState> {
    return (await fetch(`${this.url}/mock`, { method: 'POST', body: JSON.stringify(order) })).json();
  }
  async signIn(path = '/') {
    await this.page.goto(this.url + path);
    await this.page.getByLabel('Password').fill('likho');
    await this.page.getByRole('button', { name: 'Sign in' }).click();
    await expect(this.page.getByRole('link', { name: 'Settings' })).toBeVisible();
    await this.page.evaluate(() => navigator.serviceWorker.ready.then(() => undefined));
  }
  files(...names: string[]) {
    return names.map((name) => ({ name, mimeType: 'audio/ogg', buffer: Buffer.from(`audio ${name} ${Math.random()}`) }));
  }
  /** Chooses files and stops at the sending form. */
  async pick(files: { name: string; mimeType: string; buffer: Buffer }[]) {
    await this.page.locator('input[type=file]').first().setInputFiles(files);
    await expect(this.page.getByRole('heading', { level: 1, name: /^Send/ })).toBeVisible();
    if (files.length) await expect(this.sendButton).toBeEnabled();
  }
  get sendButton() { return this.page.locator('.send-bar button'); }
  heading(name: string | RegExp) { return this.page.getByRole('heading', { name }); }
  async open(part: string) {
    const note = (await this.mock()).notes.find((n) => n.filename.includes(part))!;
    await this.page.goto(`${this.url}/n/${note.id}`);
    await expect(this.page.locator('.note-head')).toBeVisible();
    return note;
  }
  /** What Android does when a file is shared to an installed app: a form POST navigation. */
  async share(...names: string[]) {
    await this.page.evaluate((list) => {
      const form = document.createElement('form');
      form.method = 'POST'; form.action = '/share'; form.enctype = 'multipart/form-data';
      const input = document.createElement('input');
      input.type = 'file'; input.name = 'files'; input.multiple = true;
      const data = new DataTransfer();
      for (const name of list) data.items.add(new File([`shared ${name} ${Math.random()}`], name, { type: 'audio/ogg; codecs=opus' }));
      input.files = data.files;
      form.append(input);
      document.body.append(form);
      form.submit();
    }, names);
    await this.page.waitForURL(/\/send\?share=/);
  }
}

export const test = base.extend<{ likho: Likho }, { server: string }>({
  server: [async ({}, use, info) => {
    const port = 8900 + (process.pid % 500) + info.workerIndex;
    const child = spawn('node', ['mock/server.mjs'], { env: { ...process.env, PORT: String(port), DEMO: '' } });
    await new Promise<void>((resolve, reject) => {
      child.stdout.once('data', () => resolve());
      child.stderr.on('data', (d) => process.stderr.write(d));
      child.once('exit', () => reject(new Error('The mock did not start')));
    });
    await use(`http://127.0.0.1:${port}`);
    child.kill();
  }, { scope: 'worker' }],
  likho: async ({ page, server }, use) => {
    const likho = new Likho(page, server);
    await likho.mock({ reset: true });
    const errors: string[] = [];
    const outside: string[] = [];
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('request', (r) => { if (!r.url().startsWith(server) && !/^(blob|data):/.test(r.url())) outside.push(r.url()); });
    await use(likho);
    expect(errors, 'script errors').toEqual([]);
    expect(outside, 'requests to other sites').toEqual([]);
  },
});
export { expect };
