import { cpSync, createReadStream, existsSync, statSync } from 'node:fs'
import { dirname, join, normalize, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

import react from '@vitejs/plugin-react'
import type { Plugin } from 'vite'
import { defineConfig } from 'vitest/config'

// In Docker Compose the backend is reachable as http://backend:8000; when the
// dev server runs natively it is on localhost. The browser always calls the
// same origin (/api), so no CORS configuration is needed in development.
const apiProxyTarget = process.env.VITE_API_PROXY_TARGET ?? 'http://localhost:8000'

const here = dirname(fileURLToPath(import.meta.url))
const PDFJS = resolve(here, 'node_modules/pdfjs-dist')
const PDFJS_ASSETS = ['cmaps', 'standard_fonts', 'wasm']
const PDFJS_TYPES: Record<string, string> = {
  '.bcmap': 'application/octet-stream',
  '.pfb': 'application/octet-stream',
  '.ttf': 'font/ttf',
  '.wasm': 'application/wasm',
}

/**
 * PDF.js loads character maps, the standard 14 fonts and its image decoders at run time.
 * They're served from our own origin under /pdfjs/ (the CSP allows nothing else): straight
 * from node_modules in development, copied into the build otherwise.
 */
function pdfjsAssets(): Plugin {
  let outDir = 'dist'
  return {
    name: 'documind-pdfjs-assets',
    configResolved(config) {
      outDir = resolve(config.root, config.build.outDir)
    },
    configureServer(server) {
      server.middlewares.use('/pdfjs', (req, res, next) => {
        const path = normalize(decodeURIComponent((req.url ?? '').split('?')[0]))
        const [folder] = path.split(sep).filter(Boolean)
        const file = join(PDFJS, path)
        if (!PDFJS_ASSETS.includes(folder) || !file.startsWith(PDFJS + sep) || !existsSync(file) || !statSync(file).isFile()) {
          next()
          return
        }
        const ext = file.slice(file.lastIndexOf('.'))
        res.setHeader('Content-Type', PDFJS_TYPES[ext] ?? 'application/octet-stream')
        createReadStream(file).pipe(res)
      })
    },
    closeBundle() {
      for (const folder of PDFJS_ASSETS) {
        cpSync(join(PDFJS, folder), join(outDir, 'pdfjs', folder), { recursive: true })
      }
    },
  }
}

export default defineConfig({
  plugins: [react(), pdfjsAssets()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      // SSE Ask streams must not be buffered or given a short proxy timeout.
      '/api': {
        target: apiProxyTarget,
        changeOrigin: true,
        timeout: 0,
        proxyTimeout: 0,
      },
    },
  },
  preview: { port: 4173, strictPort: true },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    restoreMocks: true,
  },
})
