import { signal } from '@preact/signals';

interface InstallEvent extends Event { prompt(): Promise<unknown> }
export const installer = signal<InstallEvent | null>(null);
export const installed = matchMedia('(display-mode: standalone)').matches;

addEventListener('beforeinstallprompt', (event) => {
  event.preventDefault();
  installer.value = event as InstallEvent;
});
addEventListener('appinstalled', () => { installer.value = null; });

export async function install() {
  await installer.value?.prompt();
  installer.value = null;
}
