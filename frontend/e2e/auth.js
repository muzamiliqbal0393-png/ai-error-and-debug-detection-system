/**
 * Sign-in helper for the end-to-end specs.
 *
 * The workspace pages sit behind a sign-in gate, so a test that only opens `/analyzer` gets the login
 * form, not the editor. This registers (or signs in to) a throwaway account through the real API and
 * puts the issued session token where the app reads it — the same path a browser takes after a human
 * signs in. There is no test-only bypass in the application.
 */
const api = (route) => `${process.env.DEBUGMIND_API_URL || 'http://127.0.0.1:8000'}${route}`

/**
 * The workspace pages are behind a sign-in gate, so a test that only opens `/analyzer` gets the
 * login form, not the editor. This registers (or signs in to) a throwaway account through the real
 * API and puts the issued session token where the app reads it, which is the same path the browser
 * takes after a human signs in. No test-only bypass exists in the app.
 */
export async function signIn(page, email = `e2e-${Date.now()}@debugmind.test`) {
  const password = 'e2e-password-123'
  let response = await fetch(api('/api/auth/register'), {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password, display_name: 'E2E' }),
  })
  if (response.status === 409) {
    response = await fetch(api('/api/auth/login'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    })
  }
  if (!response.ok) throw new Error(`sign-in failed: ${response.status} ${await response.text()}`)
  const session = await response.json()
  await page.addInitScript((token) => {
    window.localStorage.setItem('debugmind.session', token)
  }, session.access_token)
  return session
}

