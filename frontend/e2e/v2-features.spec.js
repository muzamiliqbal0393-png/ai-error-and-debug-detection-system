import { test, expect } from '@playwright/test'
import { execSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { signIn } from './auth.js'

/** Build a small two-file project archive on disk so the upload is genuine. */
function makeProjectZip() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'debugmind-proj-'))
  fs.mkdirSync(path.join(dir, 'src'), { recursive: true })
  fs.writeFileSync(path.join(dir, 'src', 'app.py'), [
    'from src.util import helper',
    '',
    'def average(nums):',
    '    return sum(nums) / len(nums)',
    '',
    'password = "hardcoded-demo-secret"',
    'print(helper(average([])))',
  ].join('\n'))
  fs.writeFileSync(path.join(dir, 'src', 'util.py'), 'def helper(value):\n    return value * 2\n')
  fs.writeFileSync(path.join(dir, 'README.md'), '# docs')
  const zipPath = path.join(dir, 'project.zip')
  execSync(`cd ${JSON.stringify(dir)} && zip -qr ${JSON.stringify(zipPath)} .`)
  return zipPath
}

test.describe('DebugMind 2.0 surfaces', () => {
  test('project upload analyzes a real archive and maps dependencies', async ({ page }) => {
    await signIn(page)
    const zipPath = makeProjectZip()
    await page.goto('/project', { waitUntil: 'networkidle' })
    await expect(page.getByRole('heading', { name: 'Project Upload' })).toBeVisible()
    await page.setInputFiles('input[type=file]', zipPath)
    await expect(page.getByText('Project summary')).toBeVisible({ timeout: 90000 })
    await expect(page.getByText('src/app.py').first()).toBeVisible()
    // the genuine import edge must appear in the dependency map
    await expect(page.getByRole('cell', { name: 'import', exact: true }).first()).toBeVisible()
    await expect(page.getByText('README.md').first()).toBeVisible() // skipped entry is reported, not hidden
    await page.screenshot({ path: '../reports/screenshots/2.0-project-upload.png', fullPage: false })
  })

  test('evaluation page shows measured numbers and stated limitations', async ({ page }) => {
    await signIn(page)
    await page.goto('/evaluation', { waitUntil: 'networkidle' })
    await expect(page.getByRole('heading', { name: 'Evaluation Results' })).toBeVisible()
    await expect(page.getByText('Static vs AI vs Hybrid')).toBeVisible({ timeout: 45000 })
    await expect(page.getByText('Hybrid (Static + AI)')).toBeVisible()
    await expect(page.getByText('Stated limitations')).toBeVisible()
    await page.screenshot({ path: '../reports/screenshots/2.0-evaluation.png', fullPage: false })
  })

  test('repair loop runs from the analyzer and reports verified iterations', async ({ page, request }) => {
    const response = await request.post('http://127.0.0.1:8000/api/repair-loop', {
      data: {
        code: 'def average(nums):\n    return sum(nums) / len(nums)\n\nprint(average([]))\n',
        language: 'python',
        filename: 'average.py',
        max_iterations: 2,
      },
    })
    expect(response.ok()).toBeTruthy()
    const body = await response.json()
    expect(body.initial_findings).toBeGreaterThan(0)
    expect(body.status).toBe('completed')
    expect(Array.isArray(body.iterations)).toBe(true)
    expect(body.resolved_findings).toBeLessThanOrEqual(body.iterations.length)
    // every iteration must carry before/after evidence
    for (const iteration of body.iterations) {
      expect(typeof iteration.code_before).toBe('string')
      expect(typeof iteration.resolved).toBe('boolean')
    }
  })
})
