import { useEffect, useState } from 'preact/hooks';
import { Download } from 'lucide-preact';
import { api } from './api';
import { DEVICE, plural } from './format';
import { install, installer } from './install';
import { push, readPush, turnOff, turnOn } from './push';
import { complain, outbox, pickChoices, rememberChoices, say, settings, signOut } from './state';
import type { Choices } from './types';
import { ChoiceFields, Sheet } from './ui';

const PUSH = {
  on: 'On for this browser.',
  off: 'Off for this browser.',
  blocked: 'Blocked. Allow notifications for Likho in the browser’s site settings.',
  unsupported: 'This browser has no notifications for web apps.',
  install: 'On an iPhone or iPad, add Likho to the home screen first.',
};

export function SettingsPage() {
  const [busy, setBusy] = useState(false);
  const [leaving, setLeaving] = useState<'this' | 'all' | null>(null);
  useEffect(() => { void readPush(); }, []);
  const config = settings.value;
  const save = async (choices: Choices) => {
    const before = config!;
    settings.value = { ...before, ...choices };
    try {
      settings.value = await api.saveSettings(choices);
      rememberChoices(choices);
      say('Saved');
    } catch (e) { settings.value = before; complain(e); }
  };
  const toggle = async () => {
    setBusy(true);
    try { await (push.value === 'on' ? turnOff() : turnOn()); } catch (e) { complain(e); }
    setBusy(false);
  };
  const leave = async () => {
    try { await signOut(leaving === 'all'); } catch (e) { complain(e); }
    setLeaving(null);
  };
  const waiting = outbox.value.length;
  return (
    <div class="settings">
      <h1 tabIndex={-1}>Settings</h1>
      <section class="panel" aria-labelledby="usual">
        <h2 id="usual">Usual choices</h2>
        <p class="hint">Also used by the command line and other tools.</p>
        {config ? <ChoiceFields value={pickChoices(config)} onChange={(c) => void save(c)} />
          : <p>These load when Likho can be reached.</p>}
      </section>
      <section class="panel" aria-labelledby="push">
        <h2 id="push">Notifications</h2>
        <p>{PUSH[push.value]}</p>
        {(push.value === 'on' || push.value === 'off') && (
          <button class="button" disabled={busy} onClick={() => void toggle()}>
            {push.value === 'on' ? 'Turn off' : 'Turn on'}
          </button>
        )}
      </section>
      {installer.value && (
        <section class="panel" aria-labelledby="app">
          <h2 id="app">Home screen</h2>
          <p>Install Likho to see it in the share menu.</p>
          <button class="button" onClick={() => void install()}><Download aria-hidden="true" /> Install</button>
        </section>
      )}
      <section class="panel" aria-labelledby="out">
        <h2 id="out">Sign out</h2>
        <div class="actions">
          <button class="button" onClick={() => setLeaving('this')}>This browser</button>
          <button class="button" onClick={() => setLeaving('all')}>All browsers</button>
        </div>
      </section>
      {leaving && (
        <Sheet title={leaving === 'all' ? 'Sign out of all browsers?' : 'Sign out of this browser?'} onClose={() => setLeaving(null)}>
          <p>
            Text saved here for reading offline is removed. Your notes stay in Likho.
            {waiting > 0 && ` ${plural(waiting, 'voice note')} not sent yet will stay on this ${DEVICE}.`}
          </p>
          <button class="button primary" onClick={() => void leave()}>Sign out</button>
        </Sheet>
      )}
    </div>
  );
}
