/// <reference types="vitest/config" />
import { readFileSync } from 'node:fs'
import { fileURLToPath, URL } from 'node:url'
import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'

const CSP_NONCE_PLACEHOLDER = '%CSP_NONCE%'
const DEFAULT_DEV_BACKEND_PORT = '8000'

/** Backend port of a local install: BACKEND_PORT is configurable, the dev proxy must follow it. */
function devBackendPort(): string {
  const raw = (process.env.VITE_DEV_BACKEND_PORT || '').trim()
  return /^\d{1,5}$/.test(raw) ? raw : DEFAULT_DEV_BACKEND_PORT
}

/** Local Vite proxy: satisfy ENFORCE_HTTPS on prod-like backend without changing .env. */
function devApiProxy() {
  return {
    target: `http://127.0.0.1:${devBackendPort()}`,
    changeOrigin: true,
    configure: (proxy: unknown) => {
      const server = proxy as {
        on: (event: string, fn: (proxyReq: { setHeader: (name: string, value: string) => void }) => void) => void
      }
      server.on('proxyReq', (proxyReq) => {
        proxyReq.setHeader('X-Forwarded-Proto', 'https')
      })
    },
  }
}

function cspNoncePlaceholder(): Plugin {
  const injectNonce = (html: string) =>
    html
      .replace(
        /(<meta\b[^>]*\bname=["']csp-nonce["'][^>]*\bcontent=["'])([^"']*)(["'])/i,
        `$1${CSP_NONCE_PLACEHOLDER}$3`,
      )
      .replace(
        /(<script\b(?![^>]*\bnonce=)(?![^>]*\bsrc=["']https?:\/\/)[^>]*)(>)/gi,
        `$1 nonce="${CSP_NONCE_PLACEHOLDER}"$2`,
      )
      .replace(
        /(<link\b[^>]*\brel=["']modulepreload["'][^>]*)(>)/gi,
        `$1 nonce="${CSP_NONCE_PLACEHOLDER}"$2`,
      )

  return {
    name: 'csp-nonce-placeholder-pre',
    apply: 'build',
    transformIndexHtml: {
      order: 'pre',
      handler: injectNonce,
    },
  }
}

function cspNoncePlaceholderPost(): Plugin {
  const injectNonce = (html: string) =>
    html
      .replace(
        /(<script\b(?![^>]*\bnonce=)(?![^>]*\bsrc=["']https?:\/\/)[^>]*)(>)/gi,
        `$1 nonce="${CSP_NONCE_PLACEHOLDER}"$2`,
      )
      .replace(
        /(<link\b[^>]*\brel=["']modulepreload["'][^>]*)(>)/gi,
        `$1 nonce="${CSP_NONCE_PLACEHOLDER}"$2`,
      )

  return {
    name: 'csp-nonce-placeholder-post',
    apply: 'build',
    transformIndexHtml: {
      order: 'post',
      handler: injectNonce,
    },
  }
}

// Load-bearing for ACCESS_PATH: keep the entry bundle immediately before </body>
// so window.__PANEL_ACCESS_PATH__ (injected in <head> at serve time) is defined
// before panelBase reads it at module-eval time.
function tgMiniMoveScriptToBody(): Plugin {
  return {
    name: 'tg-mini-move-script-to-body',
    apply: 'build',
    enforce: 'post',
    transformIndexHtml: {
      order: 'post',
      handler(html, ctx) {
        if (!ctx.filename?.includes('tg-mini')) return html
        const scriptRe =
          /<script[^>]*src="\.\/assets\/[^"]+\.js"[^>]*><\/script>\s*/i
        const match = html.match(scriptRe)
        if (!match) return html
        const script = match[0].trim()
        return html.replace(scriptRe, '').replace('</body>', `    ${script}\n  </body>`)
      },
    },
  }
}

export default defineConfig(({ mode }) => {
  const isTgMini = mode === 'tg-mini'
  const devAccessPath = (process.env.VITE_ACCESS_PATH || '').replace(/\/+$/, '')

  const { version } = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')) as { version: string }

  return {
    define: { __PANEL_VERSION__: JSON.stringify(version) },
    plugins: [react(), cspNoncePlaceholder(), cspNoncePlaceholderPost(), ...(isTgMini ? [tgMiniMoveScriptToBody()] : [])],
    esbuild: {
      target: 'es2022',
    },
    optimizeDeps: {
      esbuildOptions: {
        target: 'es2022',
      },
    },
    base: './',
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    build: {
      target: 'es2022',
      // Never the served directory: npm run build and build:tg-mini pass --outDir explicitly, and a bare
      // `vite build` must not wipe the bundle the panel serves (scripts/swap-build.mjs puts it in place).
      outDir: isTgMini ? '../backend/app/static/tg_mini.next' : 'dist.next',
      emptyOutDir: true,
      cssCodeSplit: !isTgMini,
      modulePreload: !isTgMini,
      manifest: !isTgMini,
      rollupOptions: {
        input: isTgMini ? 'tg-mini.html' : 'index.html',
        output: isTgMini
          ? {
              // ES modules, not a single IIFE: admin screens ship as lazy chunks that the
              // backend serves only after Mini App sign-in (app/routers/tg_mini/static.py).
              format: 'es',
              entryFileNames: 'assets/tg-mini-[hash].js',
              chunkFileNames: 'assets/tg-mini-[hash].js',
              assetFileNames: 'assets/tg-mini-[hash][extname]',
            }
          : {
              // Avoid accidental product keywords in random public asset names.
              hashCharacters: 'hex',
              entryFileNames: 'assets/[hash:12].js',
              chunkFileNames: 'assets/[hash:12].js',
              assetFileNames: 'assets/[hash:12][extname]',
            },
      },
    },
    server: {
      port: 5173,
      proxy: {
        '/api': devApiProxy(),
        ...(devAccessPath
          ? {
              [`${devAccessPath}/api`]: devApiProxy(),
            }
          : {}),
      },
    },
    test: {
      environment: 'node',
      include: ['src/**/*.test.{ts,tsx}', 'scripts/**/*.test.{ts,tsx}'],
    },
  }
})
