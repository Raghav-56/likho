import { useRef, useState } from 'preact/hooks';
import { api, ApiError } from './api';
import { DEVICE, plural } from './format';
import { outbox } from './state';

export function SignIn() {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const waiting = outbox.value.length;
  const submit = async (event: Event) => {
    event.preventDefault();
    if (!input.current!.value) { setError('Enter the password.'); input.current!.focus(); return; }
    setBusy(true);
    setError('');
    try {
      await api.signIn(input.current!.value);
    } catch (e) {
      const { status, message, retryAfter } = e as ApiError;
      const minutes = Math.ceil(retryAfter / 60);
      setError(status === 401 ? 'That password is not right.'
        : status === 429 ? `Too many tries. Wait ${retryAfter ? plural(minutes, 'minute') : 'a few minutes'}, then try again.`
        : message);
      setBusy(false);
      input.current?.select();
    }
  };
  return (
    <main class="signin">
      <form class="panel" onSubmit={submit}>
        <h1 tabIndex={-1}>Sign in</h1>
        {waiting > 0 && (
          <p class="safe" role="status">
            {plural(waiting, 'voice note')} {waiting === 1 ? 'is' : 'are'} safe on this {DEVICE}. Sign in to send {waiting === 1 ? 'it' : 'them'}.
          </p>
        )}
        <input type="text" name="username" value="likho" autocomplete="username" class="unseen" tabIndex={-1} aria-hidden="true" readOnly />
        <label class="field">
          <span>Password</span>
          <input ref={input} type="password" name="password" autocomplete="current-password"
            aria-invalid={!!error} aria-describedby={error ? 'signin-error' : undefined} />
        </label>
        {error && <p class="bad" id="signin-error" role="alert">{error}</p>}
        <button class="button primary big" disabled={busy}>{busy ? 'Signing in' : 'Sign in'}</button>
      </form>
    </main>
  );
}
