import { defineConfig } from 'astro/config';
import sitemap from '@astrojs/sitemap';

export default defineConfig({
  site: 'https://haribabuthilakar.com',
  trailingSlash: 'always',
  integrations: [sitemap()],
});
