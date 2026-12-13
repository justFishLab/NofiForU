import { defineConfig } from 'astro/config';
import tailwind from '@astrojs/tailwind';

export default defineConfig({
  output: 'static',
  integrations: [tailwind({ applyBaseStyles: false })],
  build: { inlineStylesheets: 'always' },
  compressHTML: true,
  vite: { build: { assetsInlineLimit: 4096 } },
});
