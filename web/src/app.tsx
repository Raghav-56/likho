import { signal } from '@preact/signals';
import { useEffect, useRef } from 'preact/hooks';
import { ChevronLeft, Settings as Cog } from 'lucide-preact';
import { signedIn } from './api';
import { batch, Composer } from './compose';
import { Dock, List } from './list';
import { NotePage } from './note';
import { back, path } from './router';
import { SettingsPage } from './settings';
import { SignIn } from './signin';
import { toast } from './state';

const media = matchMedia('(min-width: 960px)');
const wide = signal(media.matches);
media.onchange = () => { wide.value = media.matches; };

function Header({ home }: { home: boolean }) {
  return (
    <header class="top">
      {home || wide.value
        ? <a class="mark" href="/" aria-label="Likho, all notes" lang="hi" onClick={() => { batch.value = []; }}>लिखो</a>
        : <button class="hang" onClick={back}><ChevronLeft aria-hidden="true" /> Notes</button>}
      <a class="hang icon" href="/settings" aria-label="Settings"><Cog /></a>
    </header>
  );
}

function Toast() {
  const t = toast.value;
  return (
    <div class="toast-area" role="status">
      {t && (
        <div class="toast">
          <span>{t.text}</span>
          {t.action && <button onClick={() => { toast.value = null; t.run?.(); }}>{t.action}</button>}
        </div>
      )}
    </div>
  );
}

export function App() {
  const route = path.value.split('?')[0];
  const first = useRef(true);
  const home = route === '/';
  const id = /^\/n\/([^/]+)$/.exec(route)?.[1] ?? '';
  const name = home ? 'Likho' : `${id ? 'Note' : route === '/settings' ? 'Settings' : 'Send'} - Likho`;
  const scroll = useRef(0);

  useEffect(() => {
    document.title = signedIn.value === false ? 'Sign in - Likho' : name;
    if (first.current) { first.current = false; return; }
    if (wide.value) document.querySelector('.pane')?.scrollTo(0, 0);
    else scrollTo(0, home ? scroll.current : 0);
    document.querySelector<HTMLElement>(wide.value ? '.pane h1' : 'main h1')?.focus({ preventScroll: true });
  }, [route, signedIn.value === false]);
  useEffect(() => {
    if (!home) return;
    const remember = () => { scroll.current = scrollY; };
    addEventListener('scroll', remember, { passive: true });
    return () => removeEventListener('scroll', remember);
  }, [home]);

  if (signedIn.value === false) return <><header class="top"><span class="mark" lang="hi">लिखो</span></header><SignIn /><Toast /></>;

  const page = id ? <NotePage id={id} /> : route === '/settings' ? <SettingsPage /> : <Composer />;
  return (
    <>
      <Header home={home} />
      {wide.value
        ? <main class="wide"><div class="side-list"><List current={id} composing={!id && route !== '/settings'} /></div><div class="pane">{page}</div></main>
        : <main class={home ? 'with-dock' : id ? 'with-player' : ''}>{home ? <List current="" /> : page}</main>}
      {home && !wide.value && <Dock />}
      <Toast />
    </>
  );
}
