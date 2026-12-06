/**
 * Default build configuration.
 *
 * `vite build` needs roughly 1.5–2 GB of peak memory for this app (2,645 modules). On an 8 GB
 * academic laptop with a browser open, or in a 1 GB CI container, the OS kills it at the "rendering
 * chunks" step — which is exactly what happened in our own sandbox. The build is not broken; it is
 * memory-hungry. Two supported ways to build it:
 *
 *   1. normal (recommended, CI does this):
 *        npm ci && npm run build
 *   2. low-memory (documented, for small machines):
 *        npm run build:low-memory
 *      which disables minification, drops source maps and lowers the terser/esbuild concurrency.
 *
 * Do not "fix" an OOM kill by deleting code or turning the app into a smaller one: use the profile
 * below, or build in CI (`.github/workflows/ci.yml` runs the production build on a real runner).
 */
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const lowMemory = process.env.DEBUGMIND_LOW_MEMORY_BUILD === 'true'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',
    allowedHosts: true,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
      '/docs': { target: 'http://127.0.0.1:8000', changeOrigin: true },
      '/openapi.json': { target: 'http://127.0.0.1:8000', changeOrigin: true },
    },
  },
  build: {
    chunkSizeWarningLimit: 1400,
    // The low-memory profile trades file size for peak RSS; the app is identical.
    minify: lowMemory ? false : 'esbuild',
    sourcemap: false,
    reportCompressedSize: false,
    rollupOptions: lowMemory
      ? { maxParallelFileOps: 2, output: { manualChunks: undefined } }
      : {},
  },
})
