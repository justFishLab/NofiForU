import { defineConfig } from 'astro/config';

export default defineConfig({
  // pure static — the gallery is data rendered from /manifest.json
  output: 'static',
  build: { inlineStylesheets: 'always' },
  compressHTML: true,
  vite: { build: { assetsInlineLimit: 4096 } },
});
