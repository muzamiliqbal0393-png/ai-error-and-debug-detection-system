import { test, expect } from '@playwright/test'

const BASE = process.env.PROD_BASE_URL || 'https://debugmind-ai-alpha.vercel.app'

test.describe('production fixed navigation', () => {
  test('desktop landing header stays pinned while content scrolls', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto(BASE, { waitUntil: 'networkidle' })
    const header = page.locator('header.public-header').first()
    await expect(header).toBeVisible()
    const before = await header.boundingBox()
    expect(before.y).toBe(0)
    await page.mouse.wheel(0, 1800)
    await page.waitForFunction(() => window.scrollY > 400)
    const after = await header.boundingBox()
    expect(after.y).toBe(0)
    expect(await page.evaluate(() => document.documentElement.scrollTop)).toBeGreaterThan(400)
    // content must sit below the fixed bar, not under it
    const landingTop = await page.locator('.landing').first().evaluate((el) => getComputedStyle(el).paddingTop)
    expect(parseFloat(landingTop)).toBeGreaterThanOrEqual(60)
    await page.screenshot({ path: '../reports/screenshots/production-landing-fixed-nav.png', fullPage: false })
  })

  test('mobile landing header stays pinned', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto(BASE, { waitUntil: 'networkidle' })
    const header = page.locator('header.public-header').first()
    await expect(header).toBeVisible()
    await page.mouse.wheel(0, 1400)
    await page.waitForFunction(() => window.scrollY > 300)
    const box = await header.boundingBox()
    expect(box.y).toBe(0)
    await page.screenshot({ path: '../reports/screenshots/production-mobile-fixed-nav.png', fullPage: false })
  })

  test('production analyzer produces a real analysis and keeps the topbar pinned', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 950 })
    await page.goto(`${BASE}/analyzer`, { waitUntil: 'domcontentloaded' })
    const analyze = page.getByRole('button', { name: /analy/i }).first()
    await expect(analyze).toBeEnabled({ timeout: 45000 })
    await analyze.click()
    await page.waitForURL(/\/analysis\//, { timeout: 60000 })
    await expect(page.getByRole('heading', { name: /Detected issues/i })).toBeVisible({ timeout: 60000 })
    expect(await page.getByRole('button', { name: /Share/i }).first().isVisible()).toBe(true)
    const pinned = await page.locator('.topbar').first().boundingBox()
    expect(pinned.y).toBeLessThanOrEqual(1)
    await page.mouse.wheel(0, 900)
    await page.waitForFunction(() => window.scrollY > 200, null, { timeout: 15000 }).catch(() => {})
    const afterScroll = await page.locator('.topbar').first().boundingBox()
    expect(afterScroll.y).toBeLessThanOrEqual(1)
    await page.screenshot({ path: '../reports/screenshots/production-analyzer-workspace.png', fullPage: false })
  })
})
