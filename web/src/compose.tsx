import { computed, signal } from '@preact/signals';
import { useEffect, useRef, useState } from 'preact/hooks';
import { Bell, Check, CircleAlert, CopyCheck, Download, FolderOpen, Mic, Pause, Play, RotateCw, Square, Trash2 } from 'lucide-preact';
import { reachable } from './api';
import { by, bytes, DEVICE, latest, length, plural, promise } from './format';
import type { OutboxItem } from './outbox';
import { api } from './api';
import { push, turnOn } from './push';
import { levels, pauseRecording, recording, startRecording, stopRecording } from './recorder';
import { go, path } from './router';
import {
  add, complain, discard, keep, lastChoices, notes, outbox, progress, queue, receipts, rememberChoices, say,
  sendAll, settings, workerDown,
} from './state';
import type { Receipt } from './outbox';
import type { Choices } from './types';
import { ChoiceFields, Line } from './ui';

/** Ids sent by the last tap on Send. Their receipt stays up until the person moves on. */
export const batch = signal<string[]>([]);
export const staged = computed(() => outbox.value.filter((i) => i.state === 'staged'));
const failed = computed(() => outbox.value.filter((i) => i.state === 'failed'));

const canSync = 'SyncManager' in window;

export const pickFiles = (list: FileList | File[] | null) =>
  add([...(list ?? [])].map((blob) => ({ blob, name: blob.name })), 'pick');

export function FileButton({ label, primary }: { label: string; primary?: boolean }) {
  return (
    <label class={`button ${primary ? 'primary' : ''}`}>
      <FolderOpen aria-hidden="true" /> {label}
      <input type="file" multiple accept="audio/*,video/*,.opus,.ogg,.oga,.m4a,.amr" class="unseen"
        onChange={(e) => {
          const input = e.currentTarget;
          void pickFiles(input.files).then(() => { input.value = ''; batch.value = []; go('/send'); });
        }} />
    </label>
  );
}

const player = new Audio();
const playing = signal('');
player.onended = player.onpause = () => { playing.value = ''; };
function listenTo(item: OutboxItem) {
  if (playing.value === item.id) return player.pause();
  if (player.src) URL.revokeObjectURL(player.src);
  player.src = URL.createObjectURL(item.blob);
  player.play().then(() => { playing.value = item.id; }, () => say("This browser can't play that file. It can still be sent."));
}

function saveCopy(item: OutboxItem) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(item.blob);
  link.download = item.name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}

/** One piece of audio that is still on this phone. */
export function PhoneItem({ item }: { item: OutboxItem }) {
  const done = progress.value.get(item.id);
  const on = playing.value === item.id;
  const status = item.state === 'failed' ? item.error
    : item.state === 'staged' ? bytes(item.size)
    : done === undefined ? (reachable.value ? 'Waiting to be sent' : 'Will be sent when you are back online')
    : done >= 1 ? 'Sent, waiting for the receipt' : `Sending, ${Math.floor(done * 100)}%`;
  return (
    <li class={`phone-item ${item.state}`}>
      <div class="grow">
        <span class="name" title={item.name}>{item.name}</span>
        <span class="sub">{status}</span>
        {item.state === 'waiting' && done !== undefined && <Line done={done} label={`Sending ${item.name}`} />}
      </div>
      {item.state === 'staged' && (
        <button class="icon" onClick={() => listenTo(item)} aria-label={`${on ? 'Stop' : 'Play'} ${item.name}`}>
          {on ? <Pause /> : <Play />}
        </button>
      )}
      {item.state === 'failed' && item.size > 0 && <>
        <button class="icon" onClick={() => saveCopy(item)} aria-label={`Save a copy of ${item.name}`}><Download /></button>
        <button class="icon" onClick={() => void sendAll([item])} aria-label={`Try ${item.name} again`}><RotateCw /></button>
      </>}
      {(item.state !== 'waiting' || done === undefined) && (
        <button class="icon" onClick={() => void discard(item)} aria-label={`Remove ${item.name}`}><Trash2 /></button>
      )}
    </li>
  );
}

function Recorder() {
  const state = recording.value!;
  return (
    <section class="panel recorder" aria-label="Recording">
      <div class="wave" aria-hidden="true">
        {levels.value.map((level, i) => <i key={i} style={{ transform: `scaleY(${0.04 + level * 0.96})` }} />)}
      </div>
      <p class="clock" role="timer">{length(state.seconds)}</p>
      <p class="hint">{state.paused ? 'Paused' : `Kept on this ${DEVICE} as you speak`}</p>
      <div class="actions">
        <button class="button primary" onClick={() => stopRecording(true)}><Square aria-hidden="true" /> Stop and keep</button>
        <button class="icon" onClick={pauseRecording} aria-label={state.paused ? 'Continue recording' : 'Pause recording'}>
          {state.paused ? <Mic /> : <Pause />}
        </button>
        <button class="icon" onClick={() => stopRecording(false)} aria-label="Throw this recording away"><Trash2 /></button>
      </div>
    </section>
  );
}

function BestNote({ choices }: { choices: Choices }) {
  const gpu = queue.value?.gpu;
  if (workerDown.value) return <p class="hint worker">Likho's worker isn't running. Your notes will be saved, and written when it is back.</p>;
  if (choices.quality !== 'best' || !gpu) return null;
  if (!gpu.enabled) return <p class="hint">The GPU is switched off, so your own server will write it.</p>;
  if (gpu.hours_left_today !== null && gpu.hours_left_today <= 0) return <p class="hint">Today's GPU hours are used up. The text may be late, or written on your own server.</p>;
  if (choices.urgency === 'now') return <p class="hint">Starting a GPU can take longer than that.</p>;
  return null;
}

const SHARE_TROUBLE: Record<string, string> = {
  missed: "The shared audio didn't arrive. Share it once more from the other app.",
  none: 'That share had no audio in it. In WhatsApp, hold the voice note itself, then tap Share.',
  full: 'This device has no room for the shared audio. Free some space, then share it again.',
};

export function Composer() {
  const [choices, setChoices] = useState(lastChoices);
  const touched = useRef(false);
  const [over, setOver] = useState(false);
  const params = new URLSearchParams(path.value.split('?')[1]);
  const trouble = SHARE_TROUBLE[params.get('share') ?? ''];

  // A new share starts a new form, even when the last receipt is still showing.
  useEffect(() => { if (params.has('share')) batch.value = []; }, [path.value]);
  useEffect(() => {
    if (!params.has('record')) return;
    batch.value = [];
    go('/send', true);
    void startRecording();
  }, [path.value]);
  useEffect(() => { if (!touched.current) setChoices(lastChoices()); }, [settings.value]);

  if (batch.value.length) return <Receipts />;

  const files = staged.value;
  const change = (next: Choices) => { touched.current = true; setChoices(next); rememberChoices(next); };
  const send = async () => {
    rememberChoices(choices);
    player.pause();
    batch.value = files.map((i) => i.id);
    if (path.value !== '/send') go('/send');
    else scrollTo(0, 0);
    await sendAll(files, choices);
  };

  return (
    <div class="composer" onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); void pickFiles(e.dataTransfer?.files ?? null); }}>
      <h1 tabIndex={-1}>{files.length ? `Send ${plural(files.length, 'voice note')}` : 'Send a voice note'}</h1>
      {trouble && <p class="warn" role="alert"><CircleAlert aria-hidden="true" /> {trouble}</p>}
      {recording.value ? <Recorder /> : (
        <section class={`panel files ${over ? 'over' : ''}`} aria-label="Audio">
          {files.length > 0 && <ul class="phone-items">{files.map((i) => <PhoneItem key={i.id} item={i} />)}</ul>}
          <div class="actions">
            <FileButton label={files.length ? 'Add files' : 'Choose files'} />
            <button class="button" onClick={() => void startRecording()}><Mic aria-hidden="true" /> Record</button>
          </div>
          {!files.length && <p class="hint drop-hint">Or drop audio files here</p>}
        </section>
      )}
      {failed.value.length > 0 && (
        <section class="panel" aria-label="Not accepted">
          <ul class="phone-items">{failed.value.map((i) => <PhoneItem key={i.id} item={i} />)}</ul>
        </section>
      )}
      <ChoiceFields value={choices} onChange={change} />
      <div class="send-bar">
        <BestNote choices={choices} />
        <p aria-live="polite">Text {promise(choices.urgency)}</p>
        <button class="button primary big" disabled={!files.length || !!recording.value} onClick={() => void send()}>
          {files.length > 1 ? `Send ${files.length}` : 'Send'}
        </button>
      </div>
    </div>
  );
}

function ReceiptRow({ receipt }: { receipt: Receipt }) {
  const note = notes.value.get(receipt.note.id) ?? receipt.note;
  const again = async () => {
    try { keep([await api.rerun(note.id, receipt.choices)], true); go(`/n/${note.id}`); } catch (e) { complain(e); }
  };
  return (
    <li class="phone-item">
      {receipt.duplicate ? <CopyCheck aria-hidden="true" /> : <Check aria-hidden="true" />}
      <div class="grow">
        <a class="name" href={`/n/${note.id}`}>{receipt.name}</a>
        <span class="sub">{receipt.duplicate ? 'You sent this before. Its text is kept.' : 'Received'}</span>
        {receipt.duplicate && <button class="link" onClick={() => void again()}>Write it again with these choices</button>}
      </div>
    </li>
  );
}

function AskNotifications() {
  const [busy, setBusy] = useState(false);
  const [gone, setGone] = useState(localStorage.getItem('push-asked') === '1');
  if (gone || push.value !== 'off') return null;
  const answer = () => { localStorage.setItem('push-asked', '1'); setGone(true); };
  return (
    <section class="panel ask">
      <p>Likho can tell you when the text is ready, so you don't have to look.</p>
      <div class="actions">
        <button class="button primary" disabled={busy} onClick={async () => {
          setBusy(true);
          try { await turnOn(); } catch (e) { complain(e); }
          answer();
          if (push.value === 'on') say('Notifications are on');
        }}><Bell aria-hidden="true" /> Notify me</button>
        <button class="button" onClick={answer}>Not now</button>
      </div>
    </section>
  );
}

function Receipts() {
  const ids = batch.value;
  const here = outbox.value.filter((i) => ids.includes(i.id));
  const got = ids.map((id) => receipts.value.get(id)).filter((r): r is Receipt => !!r);
  const bad = here.filter((i) => i.state === 'failed');
  const waiting = here.filter((i) => i.state !== 'failed');
  const fresh = got.filter((r) => !r.duplicate);
  const runs = fresh.map((r) => latest(notes.value.get(r.note.id) ?? r.note)).filter((t) => !!t);
  const when = runs.map((t) => t.estimated_ready_at ?? t.due_at).filter((d) => !!d).sort().at(-1);
  const title = waiting.length
    ? (reachable.value ? `Sending ${plural(waiting.length, 'voice note')}` : `Saved on this ${DEVICE}`)
    : got.length ? (fresh.length ? `Received ${plural(fresh.length, 'voice note')}` : 'Already received')
    : bad.length ? 'Not accepted' : 'Nothing left to send';
  const detail = waiting.length
    ? (!reachable.value ? `Likho can't be reached. ${canSync ? 'Sending will continue by itself when you are back online.' : 'Open Likho again when you are online to send.'}`
      : canSync ? `Saved on this ${DEVICE}. You can leave, and sending will continue.` : `Saved on this ${DEVICE}. Keep Likho open until this is done.`)
    : fresh.length && workerDown.value ? "Likho's worker isn't running, so writing starts when it is back."
    : fresh.length && when ? `Text ${by(when)}. You can close Likho.` : '';
  return (
    <div class="composer receipts">
      <div class="receipt-head" role="status">
        <h1 tabIndex={-1}>{title}</h1>
        {detail && <p>{detail}</p>}
      </div>
      {fresh.length > 0 && !waiting.length && <AskNotifications />}
      <section class="panel" aria-label="Files">
        <ul class="phone-items">
          {bad.map((i) => <PhoneItem key={i.id} item={i} />)}
          {waiting.map((i) => <PhoneItem key={i.id} item={i} />)}
          {got.filter((r) => r.duplicate).map((r) => <ReceiptRow key={r.id} receipt={r} />)}
          {fresh.map((r) => <ReceiptRow key={r.id} receipt={r} />)}
        </ul>
      </section>
      <div class="actions">
        <a class="button primary" href="/" onClick={() => { batch.value = []; }}>See all notes</a>
        <button class="button" onClick={() => { batch.value = []; }}>Send more</button>
      </div>
    </div>
  );
}
