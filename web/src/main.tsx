import { render } from 'preact';
import '@fontsource-variable/anek-devanagari/wght.css';
import './styles.css';
import { App } from './app';
import { recoverRecordings } from './recorder';
import { readPush } from './push';
import { go } from './router';
import { start } from './state';
import './install';

render(<App />, document.getElementById('app')!);
void start().then(recoverRecordings);
void readPush();

if ('serviceWorker' in navigator && import.meta.env.PROD) {
  void navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' });
  navigator.serviceWorker.addEventListener('message', (event) => { if (event.data?.open) go(event.data.open); });
}
