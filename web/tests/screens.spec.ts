import AxeBuilder from '@axe-core/playwright';
import { expect, test } from './fixture';

for (const scheme of ['light', 'dark'] as const) {
  test(`every screen fits, is accessible and has big enough targets, ${scheme}`, async ({ likho, page }) => {
    test.setTimeout(60_000);
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    const problems: string[] = [];
    const check = async (name: string) => {
      const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'best-practice']).analyze();
      problems.push(...violations.map((v) => `${name}: ${v.id} ${v.nodes[0].target} ${v.nodes[0].failureSummary?.slice(0, 160)}`));
      problems.push(...await page.evaluate((where) => {
        const out: string[] = [];
        if (document.documentElement.scrollWidth > innerWidth) out.push(`${where}: scrolls sideways`);
        for (const e of document.querySelectorAll<HTMLElement>('button, a, select, input:not(.unseen)')) {
          const r = (e.closest('label') ?? e).getBoundingClientRect();
          if (!r.width || e.matches('.unseen')) continue;
          if (r.right > innerWidth + 1 || r.left < -1) out.push(`${where}: off screen: ${e.outerHTML.slice(0, 80)}`);
          const small = e.matches('.stamp, a.name, p a, .link');
          if (!small && (r.height < 43.5 || r.width < 43.5)) out.push(`${where}: small target ${Math.round(r.width)}x${Math.round(r.height)}: ${e.outerHTML.slice(0, 80)}`);
        }
        return out;
      }, name));
    };
    await page.goto(likho.url);
    await expect(page.getByLabel('Password')).toBeVisible();
    await check('sign in');
    await likho.signIn();
    await expect(likho.heading('Send your first voice note')).toBeVisible();
    await check('first run');
    await likho.mock({ gallery: true, set: { bad: 'bad' } });
    await page.reload();
    await expect(page.locator('.row')).not.toHaveCount(0);
    await check('list');
    await likho.pick(likho.files('one.opus', 'bad.opus'));
    await check('send');
    await likho.sendButton.click();
    await expect(likho.heading('Received 1 voice note')).toBeVisible();
    await check('receipt');
    for (const part of ['WA0008', 'WA0009', 'WA0006', 'WA0004', 'A very']) {
      await likho.open(part);
      await expect(page.locator('.versions')).toBeVisible();
      await check(`note ${part}`);
    }
    await page.getByRole('button', { name: /Compare with/ }).click();
    await check('compare');
    await page.getByRole('button', { name: 'Stop comparing' }).click();
    await page.getByRole('button', { name: 'More' }).click();
    await check('more');
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Edit text' }).click();
    await check('edit');
    await page.goto(`${likho.url}/settings`);
    await expect(likho.heading('Usual choices')).toBeVisible();
    await check('settings');
    expect(problems).toEqual([]);
  });
}
