// An in-memory stand-in for the Likho server, following docs/api.md. Tests steer it through POST /mock.
import { createECDH, createHash, randomUUID } from 'node:crypto';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';

const DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png',
  '.woff2': 'font/woff2', '.webmanifest': 'application/manifest+json',
};
const HEADERS = {
  'Content-Security-Policy': "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
    + "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
};
const TEXTS = [
  ['hi', 'अरे सुनो, कल की meeting का time change हो गया है। अब सुबह दस बजे की जगह दोपहर ढाई बजे होगी, और client भी online join करेगा।', 'Are suno, kal ki meeting ka time change ho gaya hai. Ab subah das baje ki jagah dopahar dhai baje hogi, aur client bhi online join karega.'],
  ['en', 'Hi, I reached the station but the train is running about forty minutes late. Please tell everyone to start dinner without me.', null],
  ['hi', 'मम्मी ने कहा है कि घर आते समय दो किलो प्याज़, धनिया और थोड़ा अदरक ले आना। और हाँ, बिजली का बिल भी जमा करना है, आज आख़िरी तारीख़ है।', 'Mummy ne kaha hai ki ghar aate samay do kilo pyaaz, dhaniya aur thoda adrak le aana. Aur haan, bijli ka bill bhi jama karna hai, aaj aakhri tareekh hai.'],
  ['hinglish', 'Bhai maine pull request raise kar di hai, please ek baar review kar lena. Tests pass ho gaye hain lekin migration wala part thoda risky hai.', null],
];

/** A quiet tone as a WAV file, so that the player has something real to load. */
function wav(seconds) {
  const rate = 8000;
  const data = Buffer.alloc(rate * seconds * 2);
  for (let i = 0; i < rate * seconds; i++) data.writeInt16LE(Math.sin(i / 6) * 2000, i * 2);
  const head = Buffer.alloc(44);
  head.write('RIFF', 0); head.writeUInt32LE(36 + data.length, 4); head.write('WAVEfmt ', 8);
  head.writeUInt32LE(16, 16); head.writeUInt16LE(1, 20); head.writeUInt16LE(1, 22); head.writeUInt32LE(rate, 24);
  head.writeUInt32LE(rate * 2, 28); head.writeUInt16LE(2, 32); head.writeUInt16LE(16, 34);
  head.write('data', 36); head.writeUInt32LE(data.length, 40);
  return Buffer.concat([head, data]);
}
const TONE = wav(75);

const DEFAULTS = { language: 'auto', script: 'auto', quality: 'quick', urgency: 'hour', translate: false, preview: true };
let S;
function reset(options = {}) {
  for (const s of S?.streams ?? []) s.end();
  S = {
    notes: new Map(), hashes: new Map(), sessions: S?.sessions ?? new Set(), streams: new Set(), settings: { ...DEFAULTS },
    down: false, worker: true, step: 0, uploadDelay: 0, loseReply: 0, uploads: 0, bad: '', summary: true, audio: new Map(),
    gpu: { enabled: true, active: false, next_start_at: iso(25 * 60e3), hours_left_today: 1.5 }, pushes: [], log: [], edits: [],
    ...options,
  };
}
const iso = (offset = 0) => new Date(Date.now() + offset).toISOString();
const DUE = { now: 300e3, hour: 3600e3, day: 86400e3 };

function segmentsOf(text, repeat = 1) {
  const out = [];
  let t = 0.3;
  for (let i = 0; i < repeat; i++) {
    for (const piece of text.split(/(?<=[.,।])\s+/)) {
      const end = t + Math.max(1.2, piece.length * 0.06);
      out.push({ start: +t.toFixed(2), end: +end.toFixed(2), text: piece });
      t = end + 0.2;
    }
  }
  return out;
}
function makeRun(choices, extra = {}) {
  const created = extra.created_at ?? iso();
  return {
    id: randomUUID(), status: 'queued', engine: choices.quality === 'best' ? 'kaggle' : 'local', actual_engine: null,
    language: choices.language, detected_language: null, script: choices.script, requested_script: choices.script, quality: choices.quality,
    urgency: choices.urgency, due_at: new Date(Date.parse(created) + DUE[choices.urgency]).toISOString(),
    estimated_ready_at: iso(4 * 60e3), queue_position: 1, is_preview: false, translate: false, model_id: null, model_revision: null,
    text: '', edited_text: null, translation: null, segments: [], error: null, fallback_reason: null, attempts: 0,
    chunks_done: 0, chunks_total: null, created_at: created, started_at: null, finished_at: null, elapsed_seconds: null, ...extra,
  };
}
function finish(run, index = 0, repeat = 1) {
  const [lang, text, roman] = TEXTS[index % TEXTS.length];
  const segments = segmentsOf(run.script === 'roman' && roman ? roman : text, repeat);
  Object.assign(run, {
    status: 'done', segments, text: segments.map((s) => s.text).join(' '), detected_language: lang, actual_engine: run.engine,
    script: run.script === 'auto' ? (/[\u0900-\u097f]/.test(text) ? 'devanagari' : 'roman') : run.script,
    finished_at: iso(), estimated_ready_at: null, queue_position: null, chunks_done: 4, chunks_total: 4,
  });
}
function makeNote(filename, runs, extra = {}) {
  const created = extra.created_at ?? iso();
  const note = {
    id: randomUUID(), filename, content_type: 'audio/wav', size_bytes: TONE.length, sha256: randomUUID(), duration_seconds: 75,
    created_at: created, updated_at: created, status: 'queued', shown_transcript_id: null, transcripts: runs, ...extra,
  };
  settle(note);
  S.notes.set(note.id, note);
  return note;
}
function settle(note) {
  const asked = note.transcripts.filter((t) => !t.is_preview);
  note.status = asked.at(-1).status;
  const done = note.transcripts.filter((t) => t.status === 'done');
  note.shown_transcript_id = (done.filter((t) => !t.is_preview).at(-1) ?? done.at(-1))?.id ?? null;
}
function changed(note, kind = 'updated') {
  note.updated_at = iso();
  if (kind !== 'deleted') settle(note);
  const data = JSON.stringify({ note_id: note.id, kind });
  for (const s of S.streams) s.write(`id: ${++S.step}\nevent: change\ndata: ${data}\n\n`);
}

function fill(count) {
  for (let i = 0; i < count; i++) {
    const created_at = iso(-(i + 1) * 47 * 60e3);
    const run = makeRun({ ...DEFAULTS }, { created_at });
    finish(run, i);
    run.finished_at = created_at;
    makeNote(`PTT-2026111${i % 9}-WA${String(i).padStart(4, '0')}.opus`, [run], { created_at, duration_seconds: 20 + (i * 37) % 400 });
  }
}
/** One note in every state the contract has. */
function gallery() {
  const best = { ...DEFAULTS, quality: 'best' };
  const at = (m) => ({ created_at: iso(-m * 60e3) });
  const done = (choices, m, extra, index) => { const r = makeRun(choices, { ...at(m), ...extra }); const keep = r.finished_at; finish(r, index); Object.assign(r, extra, { finished_at: keep ?? iso(-m * 60e3 + 40e3) }); return r; };
  makeNote('PTT-20261228-WA0011.opus', [makeRun(DEFAULTS, { ...at(1), queue_position: 3, estimated_ready_at: iso(9 * 60e3) })], at(1));
  makeNote('PTT-20261228-WA0010.opus', [makeRun(DEFAULTS, { ...at(2), status: 'preparing', queue_position: null })], at(2));
  makeNote('PTT-20261228-WA0009.opus', [makeRun(DEFAULTS, { ...at(3), status: 'transcribing', chunks_done: 2, chunks_total: 5, queue_position: null, estimated_ready_at: iso(2 * 60e3) })], at(3));
  makeNote('PTT-20261228-WA0008.opus', [done(DEFAULTS, 4, { is_preview: true }, 0), makeRun(best, { ...at(4), status: 'waiting_for_gpu', queue_position: 1, estimated_ready_at: iso(38 * 60e3) })], at(4));
  makeNote('PTT-20261228-WA0007.opus', [makeRun(best, { created_at: iso(-90 * 60e3), status: 'waiting_for_gpu', queue_position: 2, estimated_ready_at: null })], at(90));
  makeNote('PTT-20261228-WA0006.opus', [makeRun(DEFAULTS, { ...at(95), status: 'failed', error: 'The audio could not be decoded. The file may be damaged.' })], at(95));
  makeNote('PTT-20261228-WA0005.opus', [makeRun(DEFAULTS, { ...at(96), status: 'cancelled' })], at(96));
  makeNote('PTT-20261228-WA0004.opus', [done(best, 97, { fallback_reason: 'The Kaggle session did not start in time.', actual_engine: 'local' }, 2)], at(97));
  const two = [done(DEFAULTS, 99, {}, 0), done(best, 98, {}, 0)];
  two[1].segments = two[1].segments.map((s) => ({ ...s, text: s.text.replace('दोपहर ढाई', 'दोपहर तीन') }));
  two[1].text = two[1].segments.map((s) => s.text).join(' ');
  makeNote('A very long name that someone gave to a recording of the residents association annual general meeting 2026 final version.m4a', two, at(98));
  const long = makeRun(best, at(100)); finish(long, 0, 1200);
  makeNote('lecture.mp3', [long], { ...at(100), duration_seconds: 10440 });
}

/** Moves every unfinished run one step, so a test decides when work happens. */
function tick() {
  for (const note of S.notes.values()) {
    const run = note.transcripts.find((t) => !['done', 'failed', 'cancelled'].includes(t.status));
    if (!run) continue;
    if (run.status === 'queued' || run.status === 'waiting_for_gpu') Object.assign(run, { status: 'transcribing', chunks_total: 4, chunks_done: 1, queue_position: null, started_at: iso() });
    else if (run.chunks_done < 3) Object.assign(run, { status: 'transcribing', chunks_total: 4, chunks_done: run.chunks_done + 1 });
    else finish(run);
    changed(note);
  }
}
setInterval(() => { if (S.auto) tick(); }, 1200);

const choicesFrom = (o) => ({ ...S.settings, ...Object.fromEntries(Object.keys(DEFAULTS).filter((k) => k in o).map((k) => [k, o[k]])) });
const summary = (n) => ({ ...n, transcripts: n.transcripts.map((t) => ({ ...t, segments: [], text: t.text.slice(0, 300), edited_text: t.edited_text?.slice(0, 300) ?? null })) });
const body = async (req) => { const parts = []; for await (const c of req) parts.push(c); return Buffer.concat(parts); };

async function handle(req, res) {
  const url = new URL(req.url, 'http://x');
  const send = (status, data, headers = {}) => {
    res.writeHead(status, { ...(data !== null && { 'Content-Type': 'application/json' }), ...headers });
    res.end(data === null ? undefined : JSON.stringify(data));
  };
  const p = url.pathname;
  if (p === '/mock') {
    const o = JSON.parse((await body(req)).toString() || '{}');
    if (o.reset) reset();
    if (o.set) Object.assign(S, o.set);
    if (o.expire) { S.sessions.clear(); for (const s of S.streams) s.end(); }
    if (o.fill) fill(o.fill);
    if (o.gallery) gallery();
    if (o.tick) tick();
    if (o.drop) for (const s of S.streams) s.end();
    // Edits made in another browser: [[position in the list, text]].
    for (const [index, text] of o.touch ?? []) { const n = [...S.notes.values()][index]; n.transcripts[0].edited_text = text; changed(n); }
    return send(200, { notes: [...S.notes.values()].map((n) => ({ id: n.id, filename: n.filename, edited: n.transcripts.map((t) => t.edited_text), runs: n.transcripts.map((t) => [t.quality, t.urgency, t.language, t.script, t.status]) })), uploads: S.uploads, pushes: S.pushes, log: S.log });
  }
  if (S.down) return req.socket.destroy();
  if (p === '/share' && req.method === 'POST') { await body(req); res.writeHead(303, { Location: '/send?share=missed' }); return res.end(); }
  if (!p.startsWith('/api/')) {
    if (p === '/health') return send(200, { status: 'ok' });
    let file = normalize(p).slice(1) || 'index.html';
    let data = await readFile(join(DIST, file)).catch(() => null);
    if (!data) { file = 'index.html'; data = await readFile(join(DIST, file)); }
    res.writeHead(200, { ...HEADERS, 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream', 'Cache-Control': file.startsWith('assets/') ? 'public, max-age=31536000, immutable' : 'no-cache' });
    return res.end(data);
  }
  const sid = /likho=([\w-]+)/.exec(req.headers.cookie ?? '')?.[1];
  const inside = S.sessions.has(sid);
  if (p === '/api/session') {
    if (req.method === 'POST') {
      const { password } = JSON.parse(await body(req));
      if (password === 'slow down') return send(429, { detail: 'Too many attempts.' }, { 'Retry-After': '120' });
      if (password !== 'likho') return send(401, { detail: 'Wrong password.' });
      const id = randomUUID();
      S.sessions.add(id);
      return send(204, null, { 'Set-Cookie': `likho=${id}; HttpOnly; Path=/; SameSite=Lax` });
    }
    if (!inside) return send(401, { detail: 'Sign in.' });
    if (req.method === 'DELETE') { if (url.searchParams.has('all')) S.sessions.clear(); else S.sessions.delete(sid); for (const s of S.streams) if (!S.sessions.has(s.sid)) s.end(); return send(204, null); }
    return send(200, { signed_in: true });
  }
  if (!inside) { if (req.method === 'POST') await body(req); return send(401, { detail: 'Sign in.' }); }

  if (p === '/api/settings') {
    if (req.method === 'PATCH') Object.assign(S.settings, JSON.parse(await body(req)));
    return send(200, { ...S.settings, engines: ['local', 'kaggle'], max_bytes: 95e6, max_seconds: 10800 });
  }
  if (p === '/api/queue') {
    const items = [...S.notes.values()].flatMap((n) => n.transcripts.filter((t) => !['done', 'failed', 'cancelled'].includes(t.status))
      .map((t) => ({ note_id: n.id, transcript_id: t.id, queue_position: t.queue_position, estimated_ready_at: t.estimated_ready_at })));
    const seen = S.worker ? iso(-3000) : iso(-600e3);
    return send(200, { items, gpu: S.gpu, worker_seen_at: seen, lanes_seen_at: { local: seen, kaggle: S.gpuLane === false ? null : seen } });
  };
  if (p === '/api/push/key') { const e = createECDH('prime256v1'); e.generateKeys(); return send(200, { key: e.getPublicKey().toString('base64url') }); }
  if (p === '/api/push/subscriptions') { S.pushes.push([req.method, JSON.parse(await body(req))]); return send(204, null); }
  if (p === '/api/events') {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' });
    res.write(': connected\n\n');
    res.sid = sid;
    S.streams.add(res);
    return req.on('close', () => S.streams.delete(res));
  }
  if (p === '/api/notes' && req.method === 'POST') {
    const raw = await body(req);
    S.uploads++;
    if (S.uploadDelay) await new Promise((r) => setTimeout(r, S.uploadDelay));
    const form = await new Response(raw, { headers: { 'Content-Type': req.headers['content-type'] } }).formData();
    const choices = choicesFrom(Object.fromEntries([...form].filter(([k]) => k !== 'files')));
    const items = [];
    for (const f of form.getAll('files')) {
      if (S.bad && f.name.includes(S.bad)) { items.push({ filename: f.name, duplicate: false, note: null, error: 'This file is not audio.' }); continue; }
      const data = Buffer.from(await f.arrayBuffer());
      const hash = createHash('sha256').update(data).digest('hex');
      let note = S.notes.get(S.hashes.get(hash));
      const duplicate = !!note;
      if (!note) {
        const runs = [makeRun(choices, { queue_position: S.notes.size + 1 })];
        if (choices.quality === 'best') { runs[0].status = 'waiting_for_gpu'; runs.unshift(makeRun({ ...choices, quality: 'quick' }, { is_preview: true })); }
        note = makeNote(f.name, runs, { size_bytes: data.length, duration_seconds: null });
        S.hashes.set(hash, note.id);
        S.audio.set(note.id, [data, f.type]);
        changed(note);
      }
      items.push({ filename: f.name, duplicate, note, error: null });
    }
    if (S.loseReply > 0) { S.loseReply--; return req.socket.destroy(); }
    return send(202, { items });
  }
  if (p === '/api/notes') {
    const q = (url.searchParams.get('q') ?? '').toLowerCase();
    const limit = +(url.searchParams.get('limit') ?? 50);
    const offset = +(url.searchParams.get('offset') ?? 0);
    const all = [...S.notes.values()].sort((a, b) => (a.created_at < b.created_at ? 1 : -1))
      .filter((n) => !q || n.filename.toLowerCase().includes(q) || n.transcripts.some((t) => (t.edited_text ?? t.text).toLowerCase().includes(q)));
    return send(200, { items: all.slice(offset, offset + limit).map(url.searchParams.get('view') === 'summary' && S.summary ? summary : (n) => n) });
  }
  const [, , , id, what, sub, verb] = p.split('/');
  const note = S.notes.get(id);
  if (!note) return send(404, { detail: 'Note not found.' });
  if (!what) {
    if (req.method === 'DELETE' && S.noDelete) return send(503, { detail: 'Not now.' });
    if (req.method === 'DELETE') { S.notes.delete(id); S.log.push(`delete ${id}`); changed(note, 'deleted'); return send(204, null); }
    return send(200, note);
  }
  if (what === 'rerun') {
    const run = makeRun(choicesFrom(JSON.parse(await body(req))));
    // Only the Script changed: the server spells the saved recognition again, at once.
    const same = note.transcripts.findLast((t) => t.status === 'done' && !t.is_preview && !t.fallback_reason
      && t.quality === run.quality && t.language === run.language);
    if (same && same.requested_script !== run.script) finish(run, Math.max(0, TEXTS.findIndex((x) => x.includes(same.text))));
    else if (run.quality === 'best') run.status = 'waiting_for_gpu';
    note.transcripts.push(run);
    changed(note);
    return send(202, note);
  }
  const run = note.transcripts.find((t) => t.id === sub);
  if (what === 'transcripts') {
    const { text } = JSON.parse(await body(req));
    // edits: [{ match, delay, fail }] makes one text slow or refused.
    const rule = S.edits.find((e) => text?.includes(e.match));
    if (rule?.delay) await new Promise((r) => setTimeout(r, rule.delay));
    if (rule?.fail) return send(503, { detail: 'Not now.' });
    run.edited_text = text; changed(note); return send(200, note); }
  if (what === 'runs' && verb !== 'cancel') {
    const { script } = await (req.change = body(req).then(JSON.parse));
    if (script) {
      if (['failed', 'cancelled'].includes(run.status)) return send(409, { detail: 'This Run can no longer be changed.' });
      const family = run.is_preview || run.quality === 'best' ? note.transcripts.filter((t) => t.is_preview || t.quality === 'best') : [run];
      for (const t of family) {
        if (t !== run && t.edited_text !== null) continue;
        const target = t.edited_text === null ? t : { ...t, id: randomUUID(), edited_text: null, created_at: iso() };
        if (target !== t) note.transcripts.push(target);
        const index = Math.max(0, TEXTS.findIndex((x) => x.includes(t.text)));
        Object.assign(target, { script, requested_script: script });
        if (t.status === 'done') finish(target, index);
      }
      changed(note);
      return send(200, note);
    }
  }
  if (what === 'runs') {
    if (['done', 'failed', 'cancelled'].includes(run.status)) return send(409, { detail: 'This run has already finished.' });
    if (verb === 'cancel') { for (const t of note.transcripts) if (t === run || (t.is_preview && t.status !== 'done')) t.status = 'cancelled'; }
    else { run.urgency = (await req.change).urgency; run.due_at = iso(DUE[run.urgency]); }
    changed(note);
    return send(200, note);
  }
  if (what === 'audio') {
    const [data, type] = S.audio.get(id) ?? [TONE, 'audio/wav'];
    const range = /bytes=(\d+)-(\d*)/.exec(req.headers.range ?? '');
    const from = range ? +range[1] : 0;
    const to = range?.[2] ? +range[2] : data.length - 1;
    res.writeHead(range ? 206 : 200, { 'Content-Type': type, 'Accept-Ranges': 'bytes', 'Content-Length': to - from + 1, ...(range && { 'Content-Range': `bytes ${from}-${to}/${data.length}` }) });
    return res.end(data.subarray(from, to + 1));
  }
  if (what === 'export') {
    const t = note.transcripts.find((r) => r.id === url.searchParams.get('transcript_id'));
    res.writeHead(200, { 'Content-Type': 'text/plain', 'Content-Disposition': `attachment; filename="note.${sub}"` });
    return res.end(t.edited_text ?? t.text);
  }
  return send(404, { detail: 'Not found.' });
}

reset();
if (process.env.DEMO) { gallery(); fill(60); S.auto = true; }
const port = Number(process.env.PORT ?? 8790);
createServer((req, res) => handle(req, res).catch((e) => { console.error(e); res.destroy(); }))
  .listen(port, '127.0.0.1', () => console.log(`Mock Likho on http://127.0.0.1:${port}  password: likho`));
