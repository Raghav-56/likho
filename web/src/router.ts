import { signal } from '@preact/signals';

export const path = signal(location.pathname + location.search);
let depth = 0;

export function go(to: string, replace = false) {
  if (to === path.value) return;
  if (replace) history.replaceState(history.state, '', to);
  else history.pushState({ depth: ++depth }, '', to);
  path.value = to;
}

/** Back in history when we came from inside the app, otherwise to the list. */
export function back() {
  if (depth > 0) history.back();
  else go('/', true);
}

addEventListener('popstate', () => {
  depth = history.state?.depth ?? 0;
  path.value = location.pathname + location.search;
});

addEventListener('click', (event: MouseEvent) => {
  const link = (event.target as Element).closest?.('a');
  if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey) return;
  if (link.origin !== location.origin || link.target || link.hasAttribute('download')) return;
  event.preventDefault();
  go(link.pathname + link.search);
});
