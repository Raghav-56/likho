import { signal } from '@preact/signals';
import { tx } from './db';
import { DEVICE } from './format';
import { add, say } from './state';

export const recording = signal<{ paused: boolean; seconds: number } | null>(null);
export const levels = signal<number[]>([]);

interface Chunk { recording: string; name: string; type: string; blob: Blob }

let recorder: MediaRecorder | undefined;
let starting = false;
let keep = true;

const TYPES = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus'];

const chunksOf = (id: string) =>
  tx<Chunk[]>('chunks', 'readonly', (s) => s.index('recording').getAll(id));
const dropChunks = (id: string) => tx('chunks', 'readwrite', (s) => {
  const cursor = s.index('recording').openKeyCursor(id);
  cursor.onsuccess = () => { if (cursor.result) { s.delete(cursor.result.primaryKey); cursor.result.continue(); } };
});

/** True once this recording is an ordinary unsent note. Until then its pieces stay where they are. */
async function finish(id: string): Promise<boolean> {
  const chunks = await chunksOf(id);
  if (chunks.length) {
    const blob = new Blob(chunks.map((c) => c.blob), { type: chunks[0].type });
    if (!await add([{ blob, name: chunks[0].name }], 'record')) {
      unfinished = true;
      say(`Your recording is safe, but this ${DEVICE} has no room to get it ready. Free some space, then open Likho again.`,
        undefined, undefined, 12_000);
      return false;
    }
  }
  await dropChunks(id);
  return true;
}
/** Some recording could not be finished for lack of room. */
let unfinished = false;
document.addEventListener('visibilitychange', () => {
  if (unfinished && !recorder && document.visibilityState === 'visible') void recoverRecordings();
});

export async function startRecording() {
  if (recorder || starting) return;
  starting = true;
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: true } });
  } catch (error) {
    const name = (error as DOMException).name;
    say(name === 'NotAllowedError' ? 'Likho may not use the microphone. Allow it in the browser’s site settings.'
      : name === 'NotFoundError' ? 'This device has no microphone.'
      : 'The microphone could not be started. Another app may be using it.', undefined, undefined, 8000);
    return;
  } finally {
    starting = false;
  }
  const id = crypto.randomUUID();
  // Held while recording, so that another tab does not take these pieces for a crashed recording.
  let release = () => {};
  void navigator.locks.request(`recording-${id}`, () => new Promise<void>((r) => { release = r; }));
  const type = TYPES.find((t) => MediaRecorder.isTypeSupported(t)) ?? '';
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  const name = `Recording ${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} `
    + `${pad(now.getHours())}.${pad(now.getMinutes())}.${pad(now.getSeconds())}.${type.includes('mp4') ? 'm4a' : 'webm'}`;
  const mine = recorder = new MediaRecorder(stream, { mimeType: type, audioBitsPerSecond: 48_000 });
  keep = true;
  let writing: Promise<unknown> = Promise.resolve();
  mine.ondataavailable = ({ data }) => {
    if (!data.size) return;
    writing = writing
      .then(() => tx('chunks', 'readwrite', (s) => s.add({ recording: id, name, type: mine.mimeType, blob: data })))
      .catch(() => { if (mine.state !== 'inactive') mine.stop(); say('This device is out of room, so recording stopped.'); });
  };

  const context = new AudioContext();
  const analyser = context.createAnalyser();
  analyser.fftSize = 1024;
  context.createMediaStreamSource(stream).connect(analyser);
  const wave = new Float32Array(analyser.fftSize);
  let elapsed = 0;
  let last = performance.now();
  levels.value = [];
  recording.value = { paused: false, seconds: 0 };
  const timer = setInterval(() => {
    const at = performance.now();
    const paused = mine.state === 'paused';
    if (!paused) {
      elapsed += at - last;
      analyser.getFloatTimeDomainData(wave);
      const loud = Math.sqrt(wave.reduce((sum, v) => sum + v * v, 0) / wave.length);
      levels.value = [...levels.value.slice(-59), Math.min(1, loud * 5)];
    }
    last = at;
    recording.value = { paused, seconds: elapsed / 1000 };
  }, 100);
  const awake = await navigator.wakeLock?.request('screen').catch(() => undefined);

  mine.onstop = async () => {
    clearInterval(timer);
    stream.getTracks().forEach((t) => t.stop());
    void context.close();
    void awake?.release();
    try {
      await writing;
      if (keep) await finish(id); else await dropChunks(id);
    } catch {
      unfinished = true; // the pieces are still stored
    }
    release();
    recorder = undefined;
    recording.value = null;
  };
  // A call or an unplugged microphone ends the track. Keep what was said.
  stream.getAudioTracks()[0].onended = () => { if (mine.state !== 'inactive') mine.stop(); };
  mine.start(1000);
}

export const pauseRecording = () => { if (recorder?.state === 'paused') recorder.resume(); else recorder?.pause(); };
export function stopRecording(save: boolean) { keep = save; if (recorder?.state !== 'inactive') recorder?.stop(); }

addEventListener('beforeunload', (event) => { if (recording.value) event.preventDefault(); });

/** Turns recordings cut off by a crash or a closed page into ordinary unsent notes. */
export async function recoverRecordings() {
  unfinished = false;
  const all = await tx<Chunk[]>('chunks', 'readonly', (s) => s.getAll());
  for (const id of new Set(all.map((c) => c.recording))) {
    await navigator.locks.request(`recording-${id}`, { ifAvailable: true }, async (lock) => {
      if (!lock) return;
      if (await finish(id)) say('A recording that was cut off has been kept.');
    });
  }
}
