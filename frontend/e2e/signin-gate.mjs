/**
 * FR-9 acceptance: the workspace is unreachable without signing in.
 *
 * Written against a real Chromium because the previous claim ("verified in a browser") was false and
 * no automated check existed to catch that. Every assertion here is a thing a reviewer would try by
 * hand: open a deep link while signed out, sign up, reload, sign out, go back.
 *
 * Run with the built UI served by the API (single-origin mode):
 *   DEBUG_FRONTEND_DIST_DIR=frontend/dist uvicorn app.main:app --port 8200
 *   node e2e/signin-gate.mjs http://127.0.0.1:8200
 */
import { chromium } from 'playwright'

const BASE = process.argv[2] || 'http://127.0.0.1:8200'
const EXECUTABLE = process.env.CHROME_PATH || undefined
let passed = 0
let failed = 0

function check(name, condition, detail = '') {
  if (condition) { passed += 1; console.log(`  PASS  ${name}`) }
  else { failed += 1; console.log(`  FAIL  ${name} ${detail}`) }
}

const browser = await chromium.launch({ executablePath: EXECUTABLE, args: ['--no-sandbox'] })
const context = await browser.newContext()
const page = await context.newPage()
const pageErrors = []
page.on('pageerror', (error) => pageErrors.push(error.message))

const email = `gate-${Date.now()}@example.com`
const password = 'StrongPass123'

try {
  // 1. A deep link while signed out must land on the sign-in page, remembering where we were going.
  await page.goto(`${BASE}/analyzer`, { waitUntil: 'networkidle' })
  check('signed out, /analyzer redirects to /login', page.url().includes('/login'), page.url())
  check('the intended destination is remembered', page.url().includes('next=%2Fanalyzer'), page.url())
  check('the sign-in form is rendered', await page.locator('input[type=email]').count() === 1)

  // 2. The workspace content must NOT be in the DOM behind the redirect.
  const body = await page.locator('body').innerText()
  check('no workspace navigation leaks while signed out',
        !body.includes('Review Queue') && !body.includes('Model Training'))

  // 3. Create an account through the UI.
  await page.goto(`${BASE}/register`, { waitUntil: 'networkidle' })
  await page.fill('#display-name', 'Gate Tester')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL('**/dashboard', { timeout: 15000 }).catch(() => {})
  check('after registering the user reaches the dashboard', page.url().includes('/dashboard'), page.url())
  // The dashboard chunk is lazy-loaded; wait for the shell rather than reading the DOM instantly.
  await page.locator('.sidebar-nav').waitFor({ timeout: 15000 }).catch(() => {})
  const signedInBody = await page.locator('body').innerText()
  check('the workspace navigation is now present', signedInBody.includes('Code Analyzer'))
  check('the signed-in account is shown', signedInBody.includes('Gate Tester') || signedInBody.includes(email))

  // 4. A reload keeps the session (the token is re-validated, not merely trusted).
  await page.reload({ waitUntil: 'networkidle' })
  check('a reload keeps the user signed in', page.url().includes('/dashboard'), page.url())

  // 5. Deep link while signed in works.
  await page.goto(`${BASE}/history`, { waitUntil: 'networkidle' })
  check('a deep link works while signed in', page.url().includes('/history'), page.url())

  // 6. Sign out, then a protected route must bounce again.
  await page.click('button[aria-label="Sign out"]')
  await page.waitForURL('**/login', { timeout: 10000 }).catch(() => {})
  check('signing out returns to /login', page.url().includes('/login'), page.url())
  await page.goto(`${BASE}/dashboard`, { waitUntil: 'networkidle' })
  check('after signing out /dashboard redirects again', page.url().includes('/login'), page.url())
  const tokenLeft = await page.evaluate(() => window.localStorage.getItem('debugmind.session'))
  check('the token is removed from localStorage', !tokenLeft, String(tokenLeft))

  // 7. A tampered token must be rejected, not accepted.
  await page.evaluate(() => window.localStorage.setItem('debugmind.session', 'not.a.real.token'))
  await page.goto(`${BASE}/dashboard`, { waitUntil: 'networkidle' })
  check('a forged token does not open the workspace', page.url().includes('/login'), page.url())

  // 8. Signing back in with the same credentials works.
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL('**/dashboard', { timeout: 15000 }).catch(() => {})
  check('signing in again works', page.url().includes('/dashboard'), page.url())

  // 9. No uncaught page errors through the whole flow.
  check('no uncaught page errors', pageErrors.length === 0, pageErrors.join(' | '))
} finally {
  await browser.close()
  console.log(`\n${passed} passed, ${failed} failed`)
  process.exit(failed === 0 ? 0 : 1)
}
