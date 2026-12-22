import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

// Strict CSP for the built pages (dev needs inline styles for HMR, so build only).
// frame-ancestors, HSTS and COOP must be sent as headers by the host; see README.md.
const CSP = [
  "default-src 'self'",
  "script-src 'self' 'wasm-unsafe-eval'",
  "style-src 'self'",
  "img-src 'self' data:",
  "connect-src 'self'",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
].join('; ');

const csp = {
  name: 'csp',
  apply: 'build',
  transformIndexHtml: (html) =>
    html.replace('<head>', `<head>\n    <meta http-equiv="Content-Security-Policy" content="${CSP}">`),
};

// Canonical address, link preview and sitemap need the real address, and nothing is hosted yet.
// Set SITE_URL=https://example.org when building for a host; without it they are left out.
const site = process.env.SITE_URL && new URL('/', process.env.SITE_URL).href;
const seo = {
  name: 'seo',
  apply: 'build',
  transformIndexHtml: (html, { path }) =>
    site && path === '/index.html'
      ? html.replace('</title>', `</title>
    <link rel="canonical" href="${site}">
    <meta property="og:url" content="${site}">
    <meta property="og:image" content="${site}og.png">
    <meta property="og:image:alt" content="The Today view of Canvas App with sample data">`)
      : html,
  generateBundle() {
    if (!site) return;
    this.emitFile({ type: 'asset', fileName: 'robots.txt', source: `User-agent: *\nAllow: /\nSitemap: ${site}sitemap.xml\n` });
    this.emitFile({ type: 'asset', fileName: 'sitemap.xml', source: `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>${site}</loc></url></urlset>\n` });
  },
};

export default defineConfig({
  plugins: [svelte(), csp, seo],
  build: {
    target: 'es2022',
    rollupOptions: { input: { landing: 'index.html', app: 'app/index.html' } },
  },
});
