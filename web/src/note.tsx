import { signal, useSignalEffect } from '@preact/signals';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import { Check, CircleAlert, Copy, Ellipsis, Pause, Pencil, Play, Redo2, Share2, Trash2, Undo2 } from 'lucide-preact';
import { api, reachable } from './api';
import { cacheGet, cachePut } from './db';
import { align } from './diff';
import {
  day, describe, DEVANAGARI, DEVICE, LANGUAGE, latest, length, open, QUALITY, SCRIPT, shown, textOf, time, URGENCY,
} from './format';
import { back } from './router';
import { complain, deleteNote, type Draft, draftKey, dropDraft, isFull, keep, lastChoices, loadNote, notes, pickChoices, say } from './state';
import type { Choices, Language, Note, Segment, Transcript, Urgency } from './types';
import { ChoiceFields, Hanging, Sheet, State } from './ui';

// ---- player

const now = signal(0);

function Player({ note, audio }: { note: Note; audio: { current: HTMLAudioElement | null } }) {
  const [on, setOn] = useState(false);
  const [broken, setBroken] = useState(false);
  const [speed, setSpeed] = useState(() => Number(localStorage.getItem('speed')) || 1);
  const [total, setTotal] = useState(note.duration_seconds ?? 0);
  const at = now.value;
  useEffect(() => { now.value = 0; setBroken(false); return () => { now.value = 0; }; }, [note.id]);
  useEffect(() => { if (note.duration_seconds) setTotal(note.duration_seconds); }, [note.duration_seconds]);
  useEffect(() => { if (audio.current) audio.current.playbackRate = speed; }, [speed]);
  const toggle = () => {
    const el = audio.current!;
    if (el.paused) el.play().catch(() => undefined); else el.pause();
  };
  const next = { 1: 1.5, 1.5: 2, 2: 1 }[speed] ?? 1;
  return (
    <div class="player">
      <audio ref={audio} src={api.audio(note.id)} preload="none"
        onPlay={(e) => { e.currentTarget.playbackRate = speed; setOn(true); }} onPause={() => setOn(false)}
        onTimeUpdate={(e) => { now.value = e.currentTarget.currentTime; }}
        onDurationChange={(e) => { if (Number.isFinite(e.currentTarget.duration)) setTotal(e.currentTarget.duration); }}
        onError={() => setBroken(true)} />
      {broken ? (
        <p>
          {reachable.value ? "This browser can't play this file. " : 'The audio plays when Likho can be reached. '}
          {reachable.value ? <a href={api.audio(note.id)} download={note.filename}>Download it</a>
            : <button class="link" onClick={() => { setBroken(false); audio.current?.load(); }}>Try again</button>}
        </p>
      ) : <>
        <button class="icon play" onClick={toggle} aria-label={on ? 'Pause' : 'Play'}>{on ? <Pause /> : <Play />}</button>
        <input type="range" min={0} max={total || 1} step={0.1} value={at} aria-label="Position"
          aria-valuetext={`${length(at)} of ${length(total)}`} style={{ '--at': `${total ? (at / total) * 100 : 0}%` }}
          onInput={(e) => { const t = Number(e.currentTarget.value); now.value = t; audio.current!.currentTime = t; }} />
        <span class="times">{length(at)}{total ? ` / ${length(total)}` : ''}</span>
        <button class="speed" onClick={() => { setSpeed(next); localStorage.setItem('speed', String(next)); }}
          aria-label={`Speed ${speed} times. Change to ${next} times.`}>{speed}×</button>
      </>}
    </div>
  );
}

// ---- text

interface Line extends Segment { index: number }

function paragraphs(segments: Segment[]): Line[][] {
  const out: Line[][] = [];
  let size = 0;
  segments.forEach((s, index) => {
    const before = segments[index - 1];
    const pause = before ? s.start - before.end : Infinity;
    if (pause > 1.5 || (size > 320 && /[.?!।]\s*$/.test(before?.text ?? '')) || size > 700) { out.push([]); size = 0; }
    out.at(-1)!.push({ ...s, index });
    size += s.text.length;
  });
  return out;
}

function Timed({ segments, play }: { segments: Segment[]; play: (at: number) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const blocks = useMemo(() => paragraphs(segments), [segments]);
  // Marked by hand: rendering thousands of lines four times a second would stutter on a phone.
  useSignalEffect(() => {
    const t = now.value;
    let low = 0;
    let high = segments.length;
    while (low < high) { const mid = (low + high) >> 1; if (segments[mid].start <= t) low = mid + 1; else high = mid; }
    const hit = t > 0 && segments[low - 1]?.end >= t ? low - 1 : -1;
    const old = box.current?.querySelector('.now');
    if (old?.getAttribute('data-i') === String(hit)) return;
    old?.classList.remove('now');
    if (hit >= 0) box.current?.querySelector(`[data-i="${hit}"]`)?.classList.add('now');
  });
  const click = (event: MouseEvent) => {
    const index = (event.target as Element).closest('[data-i]')?.getAttribute('data-i');
    if (index && getSelection()?.isCollapsed !== false) play(segments[Number(index)].start);
  };
  return (
    <div class="text timed" ref={box} onClick={click}>
      {blocks.map((block) => (
        <p key={block[0].index} lang={DEVANAGARI.test(block[0].text) ? 'hi' : undefined}>
          <button class="stamp" onClick={() => play(block[0].start)} aria-label={`Play from ${length(block[0].start)}`}>
            {length(block[0].start)}
          </button>
          {block.map((line) => <span key={line.index} data-i={line.index}>{line.text.trim()} </span>)}
        </p>
      ))}
    </div>
  );
}

function Plain({ text }: { text: string }) {
  return (
    <div class="text">
      {text.split(/\n+/).map((p, i) => <p key={i} lang={DEVANAGARI.test(p) ? 'hi' : undefined}>{p}</p>)}
    </div>
  );
}

function Editor({ note, transcript, done }: { note: Note; transcript: Transcript; done: () => void }) {
  const [state, setState] = useState<'' | 'saving' | 'saved' | 'kept'>('');
  const area = useRef<HTMLTextAreaElement>(null);
  const timer = useRef(0);
  const dirty = useRef(false);
  const save = async (keepalive = false) => {
    clearTimeout(timer.current);
    if (!dirty.current) return;
    dirty.current = false;
    const text = area.current!.value;
    setState('saving');
    try {
      const next = await api.edit(note.id, transcript.id, text === transcript.text ? null : text, keepalive);
      keep([next], true);
      if (!dirty.current) await dropDraft(transcript.id);
      setState('saved');
    } catch {
      dirty.current = true;
      setState('kept');
      timer.current = window.setTimeout(save, 10_000);
    }
  };
  useEffect(() => {
    void cacheGet<Draft>(draftKey(transcript.id)).then((draft) => {
      if (draft && area.current) { area.current.value = draft.text ?? transcript.text; dirty.current = true; void save(); }
    });
    area.current!.focus();
    const leave = () => void save(true);
    addEventListener('pagehide', leave);
    return () => { removeEventListener('pagehide', leave); void save(); clearTimeout(timer.current); };
  }, []);
  return (
    <div class="editor">
      <textarea ref={area} aria-label="Transcript" defaultValue={textOf(transcript)} spellcheck={false} onInput={(e) => {
        dirty.current = true;
        const text = e.currentTarget.value;
        const draft: Draft = { note: note.id, transcript: transcript.id, text: text === transcript.text ? null : text };
        void cachePut(draftKey(transcript.id), draft);
        clearTimeout(timer.current);
        timer.current = window.setTimeout(save, 800);
      }} />
      <div class="editor-bar">
        <span role="status">
          {{ '': 'Saves as you type', saving: 'Saving', saved: 'Saved', kept: `Kept on this ${DEVICE} until Likho can be reached` }[state]}
        </span>
        <button class="button primary" onClick={() => { void save(); done(); }}><Check aria-hidden="true" /> Done</button>
      </div>
    </div>
  );
}

function Compare({ a, b, play }: { a: Transcript; b: Transcript; play: (at: number) => void }) {
  const rows = useMemo(() => align(a.segments, b.segments), [a, b]);
  const same = !!a.segments.length && !!b.segments.length;
  const sameScript = DEVANAGARI.test(a.text) === DEVANAGARI.test(b.text);
  if (!same) {
    return <div class="compare"><div class="compare-row"><Side t={a}>{a.text}</Side><Side t={b}>{b.text}</Side></div></div>;
  }
  return (
    <div class="compare">
      <p class="hint">
        {sameScript ? 'Words that differ are marked.' : 'These use different letters, so differences are not marked.'}
        {(a.edited_text ?? b.edited_text) !== null && ' Your edits are left out.'}
      </p>
      {rows.map((row) => sameScript && [...row.a, ...row.b].every((w) => !w.changed) ? (
        <p class="compare-same" key={row.start} lang={DEVANAGARI.test(a.text) ? 'hi' : undefined}>{row.a.map((w) => w.text).join(' ')}</p>
      ) : (
        <div class="compare-row" key={row.start}>
          <button class="stamp" onClick={() => play(row.start)} aria-label={`Play from ${length(row.start)}`}>{length(row.start)}</button>
          {[row.a, row.b].map((side, i) => (
            <Side key={i} t={i ? b : a}>
              {side.length ? side.map((w, k) => <span key={k}>{w.changed && sameScript ? <mark>{w.text}</mark> : w.text} </span>) : <em>Nothing here</em>}
            </Side>
          ))}
        </div>
      ))}
    </div>
  );
}

function Side({ t, children }: { t: Transcript; children: preact.ComponentChildren }) {
  return (
    <div class="side">
      <p class="which">{versionName(t)}</p>
      <p lang={DEVANAGARI.test(t.text) ? 'hi' : undefined}>{children}</p>
    </div>
  );
}

// ---- versions

const scriptOf = (t: Transcript) =>
  t.script !== 'auto' ? t.script : DEVANAGARI.test(t.text) ? 'devanagari' : 'roman';
const hindi = (t: Transcript) =>
  DEVANAGARI.test(t.text) || t.language === 'hi' || t.language === 'hinglish'
  || ['hi', 'hindi', 'hinglish'].includes(t.detected_language?.toLowerCase() ?? '');
const versionName = (t: Transcript) =>
  `${QUALITY[t.quality]}${t.is_preview ? ' preview' : ''}${hindi(t) ? `, ${SCRIPT[scriptOf(t)]}` : ''}`;

const spoken = (t: Transcript) =>
  LANGUAGE[(t.language === 'auto' ? t.detected_language : t.language) as Language] ?? t.detected_language ?? '';

function Origin({ t, waitingFor }: { t: Transcript; waitingFor?: Transcript }) {
  if (t.fallback_reason) {
    return (
      <p class="warn">
        <CircleAlert aria-hidden="true" />
        <span><strong>Fallback.</strong> {QUALITY[t.quality]} couldn't finish, so another model wrote this. {t.fallback_reason}</span>
      </p>
    );
  }
  if (t.is_preview) {
    return (
      <p class="warn">
        <CircleAlert aria-hidden="true" />
        <span><strong>Quick preview.</strong> {waitingFor ? `The ${QUALITY[waitingFor.quality]} version will replace it. ${whenReady(waitingFor)}` : 'Expect more mistakes than in the other versions.'}</span>
      </p>
    );
  }
  return null;
}

const whenReady = (t: Transcript) => { const s = describe(t); return s ? `${s.text}. ${s.detail ? `${s.detail}.` : ''}` : ''; };

async function copy(text: string, partial: boolean) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = document.createElement('textarea');
    area.value = text;
    document.body.append(area);
    area.select();
    const ok = document.execCommand('copy');
    area.remove();
    if (!ok) return say('This browser refused to copy. Hold the text to select it.');
  }
  say(partial ? 'Copied the text so far' : 'Copied');
}

// ---- page

export function NotePage({ id }: { id: string }) {
  const note = notes.value.get(id);
  const [state, setState] = useState<'loading' | 'ok' | 'gone' | 'offline'>('loading');
  const [chosen, setChosen] = useState<string | null>(null);
  const [against, setAgainst] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [original, setOriginal] = useState(false);
  const [sheet, setSheet] = useState<'more' | 'again' | null>(null);
  const [choices, setChoices] = useState<Choices>(lastChoices);
  const [busy, setBusy] = useState(false);
  const audio = useRef<HTMLAudioElement>(null);

  useLayoutEffect(() => {
    setChosen(null); setAgainst(null); setEditing(false); setOriginal(false); setSheet(null);
    setState(isFull(id) ? 'ok' : 'loading');
    void loadNote(id).then(setState);
  }, [id]);
  // A list refresh can replace the complete note with a shortened one.
  useEffect(() => { if (note && state === 'ok' && !isFull(id)) void loadNote(id); }, [note]);

  if (!note) {
    return (
      <div class="note empty">
        <h1 tabIndex={-1}>{state === 'loading' ? 'Opening the note' : state === 'gone' ? 'This note was deleted' : `This note is not on this ${DEVICE}`}</h1>
        {state === 'offline' && <p>It opens when Likho can be reached.</p>}
        {state !== 'loading' && <a class="button" href="/">See all notes</a>}
      </div>
    );
  }

  const run = latest(note);
  const pick = note.transcripts.find((t) => t.id === chosen) ?? shown(note)
    ?? note.transcripts.find((t) => t.status === 'done') ?? note.transcripts.find((t) => t.text) ?? run;
  const text = textOf(pick);
  const finished = note.transcripts.filter((t) => t.status === 'done' || (t.text && !open(t)))
    .sort((a, b) => (a.created_at < b.created_at ? 1 : -1));
  const other = finished.find((t) => t.id === against && t.id !== pick?.id);
  const active = note.transcripts.filter((t) => open(t) && !t.is_preview);
  const troubled = run && ['failed', 'cancelled'].includes(run.status) ? run : undefined;
  const whole = isFull(id);

  const play = (at: number) => {
    const el = audio.current;
    if (!el) return;
    const start = () => { el.currentTime = at; now.value = at + 0.01; el.play().catch(() => undefined); };
    if (el.readyState) start();
    else { el.addEventListener('loadedmetadata', start, { once: true }); el.load(); el.preload = 'auto'; }
  };
  const act = async (work: () => Promise<Note>, ok?: string) => {
    if (busy) return;
    setBusy(true);
    try { keep([await work()], true); if (ok) say(ok); } catch (e) { complain(e); }
    setBusy(false);
  };
  const again = (c: Choices, ok = 'Asked for a new version') => {
    setSheet(null);
    return act(() => api.rerun(id, c), ok);
  };
  // The same recognition in the other letters. The server can spell a finished run again at once, but it would
  // have to run the model again for a Preview or a Fallback, so those offer no switch.
  const otherScript = pick && scriptOf(pick) === 'roman' ? 'devanagari' : 'roman';
  const respelled = finished.find((t) => pick && t.status === 'done' && !t.is_preview && !t.fallback_reason && hindi(t)
    && scriptOf(t) === otherScript && t.quality === pick.quality && t.language === pick.language && t.engine === pick.engine);
  const switchable = pick?.status === 'done' && !pick.is_preview && !pick.fallback_reason && hindi(pick);
  const respell = (from: Transcript) => act(async () => {
    const before = new Set(note.transcripts.map((t) => t.id));
    const changed = await api.rerun(id, { ...pickChoices(from), quality: from.quality, urgency: 'now', script: otherScript, engine: from.engine, translate: from.translate });
    const made = changed.transcripts.find((t) => !before.has(t.id) && !t.is_preview);
    const name = otherScript === 'roman' ? 'Roman letters' : 'देवनागरी';
    if (made?.status === 'done') {
      setChosen(made.id);
      setOriginal(false);
      say(from.edited_text === null ? `Now in ${name}` : `Now in ${name}, without your edit. The edited text is still under Versions.`);
      // The link is gone, so keep the keyboard on the choice that took its place.
      requestAnimationFrame(() => document.querySelector<HTMLElement>('.script-choice input:checked')?.focus({ preventScroll: true }));
    } else say(`Writing it in ${name}`);
    return changed;
  });
  const share = async () => {
    try { await navigator.share({ text }); } catch (e) {
      if ((e as DOMException).name !== 'AbortError') void copy(text, false);
    }
  };
  const guard = (work: () => void) => () => {
    if (whole) work();
    else say(`Only the start of this text is on this ${DEVICE}. Connect to get all of it.`);
  };

  // Text comes first. What is still being written sits under it, or on its own while there is none.
  const runs = (
    <>
      {active.map((t) => (
        <section class="panel run" key={t.id} aria-label={`${QUALITY[t.quality]} version`}>
          <State progress={describe(t)!} />
          <div class="actions">
            <label class="pick inline">
              <span class="unseen">When do you need it?</span>
              <select value={t.urgency} disabled={busy}
                onChange={(e) => void act(() => api.urgency(id, t.id, e.currentTarget.value), 'Changed')}>
                {(Object.entries(URGENCY) as [Urgency, string][]).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </label>
            <button class="button" disabled={busy} onClick={() => void act(() => api.cancel(id, t.id), 'Cancelled')}>Cancel</button>
          </div>
        </section>
      ))}
      {troubled && (
        <section class="panel run" aria-label="Last try">
          <State progress={describe(troubled)!} />
          <button class="button" disabled={busy} onClick={() => void again({
            language: troubled.language, quality: troubled.quality, script: troubled.requested_script ?? troubled.script, urgency: troubled.urgency,
          }, 'Trying again')}><Redo2 aria-hidden="true" /> {troubled.status === 'failed' ? 'Try again' : 'Start again'}</button>
        </section>
      )}
    </>
  );

  return (
    <article class="note">
      <header class="note-head">
        <h1 tabIndex={-1}>{day(note.created_at)}, {time(note.created_at)}</h1>
        <p class="sub"><span class="name" title={note.filename}>{note.filename}</span></p>
      </header>

      {!text && runs}

      {pick && text && !editing && (
        <div class="tools">
          <button class="button primary copy" onClick={guard(() => void copy(text, open(pick)))}><Copy aria-hidden="true" /> Copy text</button>
          {'share' in navigator && <button class="icon" onClick={guard(() => void share())} aria-label="Share text"><Share2 /></button>}
          {pick.status === 'done' && <button class="icon" onClick={guard(() => { setAgainst(null); setEditing(true); })} aria-label="Edit text"><Pencil /></button>}
          <button class="icon" onClick={() => setSheet('more')} aria-label="More"><Ellipsis /></button>
        </div>
      )}

      {pick && text && <Origin t={pick} waitingFor={active[0]} />}
      {pick && text && !editing && !other && switchable && (respelled ? (
        <div class="script-choice">
          <Hanging quiet label="Hindi letters" options={{ devanagari: SCRIPT.devanagari, roman: SCRIPT.roman }}
            value={scriptOf(pick) as 'devanagari' | 'roman'}
            onChange={() => { setChosen(respelled.id); setOriginal(false); }} />
        </div>
      ) : !active.some((t) => t.requested_script === otherScript) && (
        <button class="link script" disabled={busy} onClick={() => void respell(pick)}>
          {otherScript === 'roman' ? 'Write it in Roman letters' : 'Write it in देवनागरी'}
        </button>
      ))}

      {pick && editing ? <Editor key={pick.id} note={note} transcript={pick} done={() => setEditing(false)} />
        : pick && other ? <>
          <button class="button" onClick={() => setAgainst(null)}><Undo2 aria-hidden="true" /> Stop comparing</button>
          <Compare a={pick} b={other} play={play} />
        </>
        : pick && text ? <>
          {pick.edited_text !== null && (
            <p class="edited">
              {original ? 'Before your edit.' : 'Edited by you.'}{' '}
              <button class="link" onClick={() => setOriginal(!original)}>{original ? 'Show your edit' : 'Show the original'}</button>
              {original && <button class="link" onClick={() => void act(() => api.edit(id, pick.id, null), 'Original restored').then(() => setOriginal(false))}>Restore the original</button>}
            </p>
          )}
          {(pick.edited_text === null || original) && pick.segments.length
            ? <Timed segments={pick.segments} play={play} />
            : <Plain text={original ? pick.text : text} />}
          {!whole && <p class="hint">{state === 'offline' ? `Only the start of this text is on this ${DEVICE}.` : 'Loading the rest'}</p>}
          {pick.translation && <section class="translation"><h2>English translation</h2><Plain text={pick.translation} /></section>}
        </>
        : pick?.status === 'done' ? <p class="none">No speech was found in this recording.</p>
        : null}

      {text && !editing && runs}

      {!editing && (
        <section class="versions" aria-labelledby="versions">
          {finished.length > 1 && <>
            <h2 id="versions">Versions</h2>
            <ul class="panel">
              {finished.map((t) => (
                <li key={t.id}>
                  <label>
                    <input type="radio" name="version" checked={t.id === pick?.id}
                      onChange={() => { setChosen(t.id); setOriginal(false); if (against === t.id) setAgainst(null); }} />
                    <span>
                      <strong>{versionName(t)}</strong>
                      <span class="sub">
                        <span>{time(t.finished_at ?? t.created_at)}</span>
                        {spoken(t) && <span>{spoken(t)}</span>}
                        {t.fallback_reason && <span>Fallback</span>}
                        {t.edited_text !== null && <span>Edited</span>}
                      </span>
                    </span>
                  </label>
                  {t.id !== pick?.id && (
                    <button class="button" onClick={guard(() => { setAgainst(t.id); document.querySelector('.tools')?.scrollIntoView(); })}
                      aria-label={`Compare with ${versionName(t)}`}>Compare</button>
                  )}
                </li>
              ))}
            </ul>
          </>}
          <div class="actions">
            <button class="button" onClick={() => {
              setChoices(run ? pickChoices({ ...run, script: run.requested_script ?? run.script }) : lastChoices());
              setSheet('again');
            }}><Redo2 aria-hidden="true" /> Write it again</button>
            {!text && <button class="button" onClick={() => { deleteNote(note); back(); }}><Trash2 aria-hidden="true" /> Delete</button>}
          </div>
        </section>
      )}

      <Player note={note} audio={audio} />

      {sheet === 'again' && (
        <Sheet title="Write it again" onClose={() => setSheet(null)}>
          <ChoiceFields value={choices} onChange={setChoices} />
          <button class="button primary big" disabled={busy} onClick={() => void again(choices)}>Write it again</button>
        </Sheet>
      )}
      {sheet === 'more' && pick && (
        <Sheet title="This note" onClose={() => setSheet(null)}>
          <ul class="menu">
            <li><a href={api.export(id, 'txt', pick.id)} download>Download text</a></li>
            {pick.segments.length > 0 && <li><a href={api.export(id, 'srt', pick.id)} download>Download subtitles (SRT)</a></li>}
            {pick.segments.length > 0 && <li><a href={api.export(id, 'vtt', pick.id)} download>Download subtitles (VTT)</a></li>}
            <li><a href={api.export(id, 'json', pick.id)} download>Download everything (JSON)</a></li>
            <li><a href={api.audio(id)} download={note.filename}>Download the audio</a></li>
            <li><button class="danger" onClick={() => { setSheet(null); deleteNote(note); back(); }}><Trash2 aria-hidden="true" /> Delete note</button></li>
          </ul>
        </Sheet>
      )}
    </article>
  );
}
