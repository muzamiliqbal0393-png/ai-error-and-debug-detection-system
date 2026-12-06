import { defineConfig } from '@playwright/test'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const frontend = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(frontend, '..')
const externalBaseURL = process.env.PLAYWRIGHT_BASE_URL

export default defineConfig({
  testDir: './e2e',
  timeout: 90000,
  expect: { timeout: 20000 },
  workers: 1,
  use: {
    baseURL: externalBaseURL || 'http://127.0.0.1:5173',
    viewport: { width: 1440, height: 1000 },
    screenshot: 'only-on-failure',
    // This sandbox has no system Chromium and no root to install one, so the browser is a
    // chrome-for-testing headless shell downloaded into the workspace with its shared libraries
    // unpacked next to it. Pointing Playwright at it keeps `npm run test:e2e` real instead of
    // skipping the suite; on a normal machine these two variables are simply unset.
    launchOptions: process.env.PLAYWRIGHT_CHROME_BIN ? {
      executablePath: process.env.PLAYWRIGHT_CHROME_BIN,
      args: ['--no-sandbox', '--disable-dev-shm-usage'],
    } : {},
  },
  webServer: externalBaseURL ? undefined : [
        // `uvicorn` is resolved through PATH rather than a hard-coded .venv path: this workspace runs
    // the backend from the system interpreter, and the previous command made the whole e2e suite
    // fail to start with "webServer was not able to start" instead of testing anything.
    // A spec walks a dozen pages and every page calls the API, so the production default of 60
    // requests/minute per client would rate-limit the *suite* rather than the app. The limit stays
    // on; it is simply widened for this local test server (production default is unchanged).
    { command: 'DEBUG_RATE_LIMIT_REQUESTS=6000 PYTHONPATH=backend python3 -m uvicorn app.main:app --host 0.0.0.0 --port 8000', cwd: root, url: 'http://127.0.0.1:8000/api/health', reuseExistingServer: true, timeout: 60000 },
    { command: 'npm run dev -- --port 5173', cwd: frontend, url: 'http://127.0.0.1:5173', reuseExistingServer: true, timeout: 30000 },
  ],
})
