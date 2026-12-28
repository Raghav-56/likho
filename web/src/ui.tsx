import type { ComponentChildren } from 'preact';
import { useEffect, useId, useRef } from 'preact/hooks';
import { X } from 'lucide-preact';
import { LANGUAGE, QUALITY, SCRIPT, URGENCY, type Progress } from './format';
import type { Choices, Language, Script } from './types';

/** Options hanging from a line. The chosen one hangs from a thicker part of it. */
export function Hanging<T extends string>(props: {
  label: string; options: Record<T, string>; value: T; onChange: (value: T) => void; hint?: string; quiet?: boolean;
}) {
  const name = useId();
  return (
    <fieldset class="hanging">
      <legend class={props.quiet ? 'unseen' : undefined}>{props.label}</legend>
      <div class="hanging-row">
        {(Object.entries(props.options) as [T, string][]).map(([value, text]) => (
          <label key={value}>
            <input type="radio" name={name} value={value} checked={value === props.value}
              aria-describedby={props.hint ? `${name}h` : undefined} onChange={() => props.onChange(value)} />
            <span>{text}</span>
          </label>
        ))}
      </div>
      {props.hint && <p class="hint" id={`${name}h`}>{props.hint}</p>}
    </fieldset>
  );
}

function Pick<T extends string>(props: {
  label: string; options: Record<T, string>; value: T; onChange: (value: T) => void;
}) {
  return (
    <label class="pick">
      <span>{props.label}</span>
      <select value={props.value} onChange={(e) => props.onChange(e.currentTarget.value as T)}>
        {(Object.entries(props.options) as [T, string][]).map(([v, text]) => <option key={v} value={v}>{text}</option>)}
      </select>
    </label>
  );
}

const QUALITY_HINT = {
  quick: 'Ready first, with the most mistakes.',
  better: 'Slower, with fewer mistakes.',
  best: 'Fewest mistakes. A Quick version comes first.',
};

export function ChoiceFields({ value, onChange }: { value: Choices; onChange: (c: Choices) => void }) {
  return (
    <div class="choices">
      <Hanging label="When do you need it?" options={URGENCY} value={value.urgency}
        onChange={(urgency) => onChange({ ...value, urgency })} />
      <Hanging label="Quality" options={QUALITY} value={value.quality} hint={QUALITY_HINT[value.quality]}
        onChange={(quality) => onChange({ ...value, quality })} />
      <div class="pair">
        <Pick<Language> label="Language" options={LANGUAGE} value={value.language}
          onChange={(language) => onChange({ ...value, language })} />
        {value.language !== 'en' && (
          <Pick<Script> label="Hindi letters" options={SCRIPT} value={value.script}
            onChange={(script) => onChange({ ...value, script })} />
        )}
      </div>
    </div>
  );
}

export function Sheet(props: { title: string; onClose: () => void; children: ComponentChildren }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const dialog = ref.current!;
    const from = document.activeElement as HTMLElement | null;
    dialog.showModal();
    return () => { dialog.close(); from?.focus?.(); };
  }, []);
  return (
    <dialog ref={ref} class="sheet" aria-labelledby={id} onCancel={(e) => { e.preventDefault(); props.onClose(); }}
      onClick={(e) => { if (e.target === e.currentTarget) props.onClose(); }}>
      <div class="sheet-body">
        <div class="sheet-head">
          <h2 id={id}>{props.title}</h2>
          <button class="icon" onClick={props.onClose} aria-label="Close"><X /></button>
        </div>
        {props.children}
      </div>
    </dialog>
  );
}

export function Line({ done, label }: { done: number; label: string }) {
  return (
    <div class="line" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100}
      aria-valuenow={Math.floor(done * 100)}>
      <span style={{ transform: `scaleX(${done})` }} />
    </div>
  );
}

export function State({ progress }: { progress: Progress }) {
  return (
    <div class={`state ${progress.tone}`}>
      <p><strong>{progress.text}</strong>{progress.detail && <span>{progress.detail}</span>}</p>
      {progress.done !== undefined && <Line done={progress.done} label="Written so far" />}
    </div>
  );
}
