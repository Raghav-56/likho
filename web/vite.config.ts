import { createHash } from 'node:crypto';
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { build, defineConfig, type Plugin } from 'vite';

const API = process.env.LIKHO_API ?? 'http://127.0.0.1:8790';

/** Builds src/sw.ts to dist/sw.js once the app's file names are known. */
function serviceWorker(): Plugin {
  return {
    name: 'likho-service-worker',
    apply: 'build',
    async closeBundle() {
      const files = readdirSync('dist', { recursive: true, withFileTypes: true })
        .filter((f) => f.isFile() && f.name !== 'sw.js')
        .map((f) => join(f.parentPath, f.name))
        .sort();
      const hash = createHash('sha256');
      for (const file of files) hash.update(file).update(readFileSync(file));
      await build({
        configFile: false,
        logLevel: 'warn',
        publicDir: false,
        define: {
          __FILES__: JSON.stringify(files.map((f) => '/' + relative('dist', f))),
          __VERSION__: JSON.stringify(hash.digest('hex').slice(0, 12)),
        },
        build: {
          emptyOutDir: false,
          outDir: 'dist',
          lib: { entry: 'src/sw.ts', formats: ['iife'], name: 'sw', fileName: () => 'sw.js' },
        },
      });
    },
  };
}

export default defineConfig({
  plugins: [serviceWorker()],
  build: { target: 'chrome116', assetsInlineLimit: 0, modulePreload: { polyfill: false } },
  // The server compares Origin with Host, so the proxy must not change Host.
  server: { proxy: { '/api': { target: API, changeOrigin: false } } },
});
