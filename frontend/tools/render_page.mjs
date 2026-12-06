/**
 * Renders a real page (with the real Layout) to a standalone HTML file, in the light theme,
 * so it can be converted to an image and inspected without a browser.
 *
 * Usage (from frontend/):  node tools/render_page.mjs /dashboard /tmp/dashboard.html
 */
import { build } from 'esbuild'
import { JSDOM } from 'jsdom'
import fs from 'node:fs'
import path from 'node:path'

const route = process.argv[2] || '/dashboard'
const outFile = process.argv[3] || `/tmp/page${route.replace(/\//g, '-')}.html`
const API = process.env.API_BASE || 'http://127.0.0.1:8000'

const dom = new JSDOM('<!doctype html><div id="root"></div>', { url: 'http://localhost' + route, pretendToBeVisual: true })
const realFetch = globalThis.fetch
const g = globalThis
g.window = dom.window
g.document = dom.window.document
g.navigator = dom.window.navigator
g.HTMLElement = dom.window.HTMLElement
g.Node = dom.window.Node
g.Event = dom.window.Event
g.MouseEvent = dom.window.MouseEvent
g.localStorage = dom.window.localStorage
g.requestAnimationFrame = (cb) => setTimeout(cb, 0)
g.cancelAnimationFrame = clearTimeout
g.matchMedia = dom.window.matchMedia
g.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
g.fetch = (u, o) => realFetch(String(u).startsWith('http') ? u : API + u, o)

const entry = `
import React from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { ToastProvider } from './src/components/Toast'
import App from './src/App'
createRoot(document.getElementById('root')).render(
  React.createElement(BrowserRouter, null,
    React.createElement(ToastProvider, null, React.createElement(App))))
`
const bundled = await build({
  stdin: { contents: entry, resolveDir: process.cwd(), loader: 'jsx' },
  bundle: true, format: 'iife', write: false, platform: 'browser', jsx: 'automatic',
  define: { 'process.env.NODE_ENV': '"development"', 'import.meta.env': '{}' },
  loader: { '.png': 'dataurl', '.webp': 'dataurl', '.jpg': 'dataurl', '.svg': 'dataurl', '.mp4': 'empty', '.webm': 'empty' },
  // monaco ships its own .css and a ?worker import that only Vite understands;
  // neither is needed for a static render of the page shell.
  external: ['*.css', '*?worker'],
})
dom.window.eval(bundled.outputFiles[0].text)

const wait = (ms) => new Promise((r) => setTimeout(r, ms))
await wait(2500)

const css = ['src/styles/global.css', 'src/styles/light-theme.css']
  .map((f) => fs.readFileSync(f, 'utf8')).join('\n')
const body = dom.window.document.getElementById('root').innerHTML
const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><style>${css}
body{width:1440px}
</style></head><body>${body}</body></html>`
fs.mkdirSync(path.dirname(outFile), { recursive: true })
fs.writeFileSync(outFile, html)
process.exit(0) // recharts keeps timers alive in jsdom; the file is already written
console.log('rendered', route, '->', outFile, (html.length / 1024).toFixed(0) + 'KB')
