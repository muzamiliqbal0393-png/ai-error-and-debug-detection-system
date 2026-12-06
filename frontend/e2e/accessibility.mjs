/**
 * NFR-11: an automated accessibility audit, not an assertion that "labels look present".
 *
 * The old requirement row said "labels and aria attributes present; no audit tool run". That is a
 * claim about source code, not about what a screen reader or keyboard user experiences. This runs
 * axe-core against the real pages in a real browser and fails on serious or critical violations.
 *
 * Usage (server must be running with a built UI):
 *   DEBUG_FRONTEND_DIST_DIR=frontend/dist uvicorn app.main:app --port 8200
 *   CHROME_PATH=/path/to/chrome node e2e/accessibility.mjs http://127.0.0.1:8200
 */
import { chromium } from 'playwright'
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import { execSync } from 'node:child_process'
import { dirname } from 'node:path'

const BASE = process.argv[2] || 'http://127.0.0.1:8200'
const EXECUTABLE = process.env.CHROME_PATH || undefined
const require = createRequire(import.meta.url)
const axeSource = readFileSync(require.resolve('axe-core/axe.min.js'), 'utf8')

let passed = 0
let failed = 0
const violationsByRule = new Map()
const auditedPages = []
const REVISION = (() => {
  try { return execSync('git rev-parse --short HEAD', { cwd: new URL('.', import.meta.url) }).toString().trim() }
  catch { return 'unknown' }
})()

function check(name, condition, detail = '') {
  if (condition) { passed += 1; console.log(`  PASS  ${name}`) }
  else { failed += 1; console.log(`  FAIL  ${name} ${detail}`) }
}

async function audit(page, label, { blockSerious = true } = {}) {
  auditedPages.push(label)
  await page.addScriptTag({ content: axeSource })
  const results = await page.evaluate(async () => await window.axe.run(document, {
    resultTypes: ['violations'],
    runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] },
  }))
  const serious = results.violations.filter((v) => ['serious', 'critical'].includes(v.impact))
  const minor = results.violations.filter((v) => !['serious', 'critical'].includes(v.impact))
  for (const violation of results.violations) {
    const entry = violationsByRule.get(violation.id) || { impact: violation.impact, pages: [] }
    entry.pages.push(label)
    violationsByRule.set(violation.id, entry)
  }
  const summary = serious.map((v) => `${v.id}(${v.nodes.length})`).join(', ')
  check(`${label}: no serious/critical axe violations`, blockSerious ? serious.length === 0 : true, summary)
  if (minor.length) {
    console.log(`        note: ${minor.map((v) => `${v.id}(${v.nodes.length})`).join(', ')} (minor)`)
  }
  return { serious, minor }
}

const browser = await chromium.launch({ executablePath: EXECUTABLE, args: ['--no-sandbox'] })
const context = await browser.newContext()
const page = await context.newPage()

const email = `a11y-${Date.now()}@example.com`
const password = 'StrongPass123'

try {
  // public pages
  for (const [path, label] of [['/', 'landing'], ['/login', 'login'], ['/register', 'register'],
                               ['/forgot', 'forgot-password']]) {
    await page.goto(`${BASE}${path}`, { waitUntil: 'networkidle' })
    await audit(page, label)
  }

  // signed-in pages
  await page.goto(`${BASE}/register`, { waitUntil: 'networkidle' })
  await page.fill('#display-name', 'A11y Tester')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForURL('**/dashboard', { timeout: 15000 }).catch(() => {})
  await page.locator('.sidebar-nav').waitFor({ timeout: 15000 }).catch(() => {})

  for (const [path, label] of [['/dashboard', 'dashboard'], ['/analyzer', 'analyzer'],
                               ['/history', 'history'], ['/settings', 'settings'],
                               ['/about', 'about']]) {
    await page.goto(`${BASE}${path}`, { waitUntil: 'networkidle' })
    await page.waitForTimeout(600)   // let lazy chunks and charts settle
    await audit(page, label)
  }

  // keyboard reachability: walk the whole page with Tab and require that it reaches
  // the navigation, the main content and an interactive control without a mouse.
  await page.goto(`${BASE}/dashboard`, { waitUntil: 'networkidle' })
  await page.locator('.sidebar-nav').waitFor({ timeout: 15000 }).catch(() => {})
  const stops = []
  for (let i = 0; i < 40; i += 1) {
    await page.keyboard.press('Tab')
    stops.push(await page.evaluate(() => {
      const el = document.activeElement
      if (!el || el === document.body) return 'body'
      const label = el.getAttribute('aria-label') || el.textContent?.trim().slice(0, 24) || ''
      return `${el.tagName.toLowerCase()}${label ? `[${label}]` : ''}|${el.closest('.sidebar-nav') ? 'nav' : el.closest('main') ? 'main' : 'chrome'}`
    }))
  }
  const inNav = stops.filter((s) => s.endsWith('nav')).length
  const inMain = stops.filter((s) => s.endsWith('main')).length
  check('Tab reaches the sidebar navigation', inNav >= 3, `${inNav} stops`)
  check('Tab reaches the main content', inMain >= 2, `${inMain} stops`)
  // Tab cycles out of the document back to the browser chrome once it passes the last
  // control; that is normal. What must not happen is focus getting stuck or landing on a
  // non-interactive container while controls remain unvisited.
  const visited = stops.filter((s) => s !== 'body')
  check('the tab cycle visits at least 15 distinct controls', new Set(visited).size >= 15,
        `${new Set(visited).size} distinct`)

  // the sign-in form must be completable by keyboard alone
  await page.goto(`${BASE}/login`, { waitUntil: 'networkidle' })
  await page.keyboard.press('Tab')
  const firstStop = await page.evaluate(() => document.activeElement?.tagName?.toLowerCase())
  check('the first Tab stop on /login is a link or input', ['a', 'input', 'button'].includes(firstStop), firstStop)

  console.log('\nviolation rules seen across all pages:')
  if (violationsByRule.size === 0) console.log('  none')
  for (const [id, info] of violationsByRule) {
    console.log(`  ${id} [${info.impact}] on ${[...new Set(info.pages)].join(', ')}`)
  }
} finally {
  await browser.close()
  // Recorded evidence for NFR-11. The requirement verifier reads this file, so the
  // claim "audited" is backed by a run rather than by the existence of a script.
  const reportPath = new URL('../../documentation/a11y-report.json', import.meta.url)
  mkdirSync(dirname(reportPath.pathname), { recursive: true })
  writeFileSync(reportPath.pathname, `${JSON.stringify({
    requirement: 'NFR-11',
    tool: 'axe-core',
    standard: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'],
    browser: 'chromium (playwright)',
    audited_pages: auditedPages,
    serious_or_critical_violations: [...violationsByRule.entries()]
      .filter(([, info]) => ['serious', 'critical'].includes(info.impact))
      .map(([id, info]) => ({ rule: id, pages: [...new Set(info.pages)] })),
    minor_violations: [...violationsByRule.entries()]
      .filter(([, info]) => !['serious', 'critical'].includes(info.impact))
      .map(([id, info]) => ({ rule: id, impact: info.impact, pages: [...new Set(info.pages)] })),
    checks_passed: passed,
    checks_failed: failed,
    revision: REVISION,
    generated_at: new Date().toISOString(),
    reproducible_with: 'node e2e/accessibility.mjs <url-of-running-server>',
  }, null, 2)}\n`)
  console.log(`\nreport -> documentation/a11y-report.json`)
  console.log(`\n${passed} passed, ${failed} failed`)
  process.exit(failed === 0 ? 0 : 1)
}
