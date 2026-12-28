import type { VNode } from 'preact';
import { useEffect, useRef } from 'preact/hooks';
import { Download, Mic, Search, X } from 'lucide-preact';
import { reachable } from './api';
import { batch, FileButton, PhoneItem, staged } from './compose';
import { day, describe, DEVICE, DEVANAGARI, latest, lengthInWords, plural, shown, textOf, time } from './format';
import { install, installed, installer } from './install';
import { go } from './router';
import { found, listed, loaded, loadMore, more, ordered, outbox, query, search, unfinished, workerDown } from './state';
import type { Note } from './types';
import { State } from './ui';

function Row({ note, current }: { note: Note; current: boolean }) {
  const run = latest(note);
  const main = shown(note) ?? note.transcripts.find((t) => t.text) ?? run;
  const text = textOf(main).slice(0, 220);
  const state = run && describe(run);
  const label = main?.is_preview && text ? 'Quick preview' : main?.fallback_reason && text ? 'Fallback' : '';
  return (
    <li>
      <a href={`/n/${note.id}`} class="row" aria-current={current ? 'page' : undefined}>
        {text
          ? <span class="snippet" lang={DEVANAGARI.test(text) ? 'hi' : undefined}>{text}</span>
          : <span class="snippet file">{note.filename}</span>}
        <span class="sub">
          <time dateTime={note.created_at}>{time(note.created_at)}</time>
          {note.duration_seconds != null && <span>{lengthInWords(note.duration_seconds)}</span>}
          {label && <span>{label}</span>}
        </span>
        {state && <State progress={state} />}
      </a>
    </li>
  );
}

// Preact skips a row whose element is the same object as last time. That keeps 2,000 notes quick.
const rows = new WeakMap<Note, VNode>();
function row(note: Note, current: boolean): VNode {
  if (current) return <Row key={note.id} note={note} current />;
  let made = rows.get(note);
  if (!made) rows.set(note, made = <Row key={note.id} note={note} current={false} />);
  return made;
}

function OnThisPhone({ composing }: { composing: boolean }) {
  // The sending form beside the list already shows the ones it is about to send.
  const items = composing ? outbox.value.filter((i) => i.state !== 'staged' && !batch.value.includes(i.id)) : outbox.value;
  if (!items.length) return null;
  const unsent = composing ? 0 : staged.value.length;
  return (
    <section class="panel phone" aria-labelledby="phone">
      <h2 id="phone">{plural(items.length, 'voice note')} on this {DEVICE}</h2>
      <ul class="phone-items">{items.slice(0, 5).map((i) => <PhoneItem key={i.id} item={i} />)}</ul>
      {items.length > 5 && <p class="hint">And {items.length - 5} more</p>}
      {unsent > 0 && (
        <button class="button primary" onClick={() => { batch.value = []; go('/send'); }}>
          {unsent === 1 ? 'Finish sending' : `Finish sending ${unsent}`}
        </button>
      )}
    </section>
  );
}

function FirstRun() {
  return (
    <section class="panel first">
      <h2>Send your first voice note</h2>
      <ol>
        {!installed && (
          <li>
            Add Likho to your home screen{installer.value
              ? <button class="button" onClick={() => void install()}><Download aria-hidden="true" /> Install</button>
              : ', from the browser menu.'}
          </li>
        )}
        <li>In WhatsApp, hold a voice note and tap Share.</li>
        <li>Choose Likho.</li>
      </ol>
      <p class="hint">You can also choose files or record here.</p>
    </section>
  );
}

export function Trouble() {
  if (!reachable.value) {
    return <p class="warn" role="status">Likho can't be reached. You are seeing what this {DEVICE} has saved.</p>;
  }
  const waiting = ordered.value.some((n) => n.transcripts.some(unfinished));
  if (workerDown.value) {
    return (
      <p class="warn" role="status">
        Likho's worker isn't running.{waiting ? ' Your notes are saved and will be written when it is back.' : ' New notes will wait until it is back.'}
      </p>
    );
  }
  return null;
}

export function List({ current, composing = false }: { current: string; composing?: boolean }) {
  const end = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLInputElement>(null);
  const list = listed.value;
  useEffect(() => {
    const observer = new IntersectionObserver((e) => { if (e[0].isIntersecting) void loadMore(); }, { rootMargin: '1200px' });
    observer.observe(end.current!);
    return () => observer.disconnect();
  }, [list.length]);

  const groups: { label: string; notes: Note[] }[] = [];
  for (const note of list) {
    const label = day(note.created_at);
    if (groups.at(-1)?.label === label) groups.at(-1)!.notes.push(note);
    else groups.push({ label, notes: [note] });
  }
  const empty = loaded.value && !ordered.value.length;

  return (
    <div class="list">
      <h1 class="unseen" tabIndex={-1}>Notes</h1>
      <Trouble />
      <OnThisPhone composing={composing} />
      {empty && !query.value ? <FirstRun /> : (
        <div class="search" role="search">
          <Search aria-hidden="true" />
          <input ref={box} type="search" aria-label="Search notes" placeholder="Search" value={query.value} enterkeyhint="search"
            onInput={(e) => void search(e.currentTarget.value)} />
          {query.value && (
            <button class="icon" aria-label="Clear search" onClick={() => { void search(''); box.current?.focus(); }}><X /></button>
          )}
        </div>
      )}
      <p class="unseen" role="status">{found.value ? plural(list.length, 'note found', 'notes found') : ''}</p>
      {(found.value?.length ?? 0) >= 200 && <p class="hint">These are the newest 200 matches.</p>}
      {found.value && !list.length && <p class="none">No note has “{query.value.trim()}” in its text or name.</p>}
      {!loaded.value && <p class="none">{reachable.value ? 'Loading notes' : `No notes are saved on this ${DEVICE}.`}</p>}
      {groups.map((group) => (
        <section key={group.label} class="day">
          <h2>{group.label}</h2>
          <ul class="panel rows">{group.notes.map((n) => row(n, n.id === current))}</ul>
        </section>
      ))}
      <div ref={end} class="end">
        {loaded.value && more.value && !found.value && list.length > 0 && !reachable.value && 'Older notes load when you are online.'}
      </div>
    </div>
  );
}

export function Dock() {
  return (
    <nav class="dock" aria-label="Add a note">
      <FileButton label="Choose files" />
      <a class="button primary" href="/send?record=1"><Mic aria-hidden="true" /> Record</a>
    </nav>
  );
}
