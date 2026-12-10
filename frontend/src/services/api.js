const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/+$/, '')
export const docsUrl = `${API_BASE}/docs`
const TOKEN_KEY = 'debugmind.apiToken'

/** Bearer token for deployments that enable DEBUG_AUTH_ENABLED. Stored per browser only. */
export function getApiToken() {
  try { return window.localStorage.getItem(TOKEN_KEY) || '' } catch { return '' }
}

export function setApiToken(token) {
  try {
    if (token) window.localStorage.setItem(TOKEN_KEY, token)
    else window.localStorage.removeItem(TOKEN_KEY)
  } catch { /* storage unavailable: requests simply run unauthenticated */ }
}

const SESSION_KEY = 'debugmind.session'

/** The account session wins; the deployment API token is the fallback for token-only deployments. */
export function getSessionToken() {
  try { return window.localStorage.getItem(SESSION_KEY) || '' } catch { return '' }
}

function authHeaders() {
  const token = getSessionToken() || getApiToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      ...authHeaders(),
      ...(options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...options.headers,
    },
  })
  const contentType = response.headers.get('content-type') || ''
  const body = contentType.includes('application/json') ? await response.json() : await response.text()
  if (!response.ok) {
    const detail = typeof body === 'object' ? body.detail : body
    if (response.status === 401) {
      const signedIn = Boolean(getSessionToken() || getApiToken())
      throw new Error(signedIn
        ? 'Your session expired. Sign in again.'
        : 'Sign in to use the workspace, or paste a deployment API token under Project Settings.')
    }
    if (response.status === 429) {
      throw new Error('Rate limit reached. Wait a moment and try again.')
    }
    throw new Error(typeof detail === 'string' ? detail : `Request failed (${response.status})`)
  }
  return body
}

export const api = {
  authStatus: () => request('/api/auth/status'),
  forgotPassword: (email) => request('/api/auth/forgot-password', { method: 'POST', body: JSON.stringify({ email }) }),
  resetPassword: (token, password) => request('/api/auth/reset-password', { method: 'POST', body: JSON.stringify({ token, password }) }),
  health: () => request('/api/health'),
  analyze: (payload) => request('/api/analyze', { method: 'POST', body: JSON.stringify(payload) }),
  upload: (file, language = 'auto') => {
    const form = new FormData(); form.append('file', file); form.append('language', language)
    return request('/api/upload', { method: 'POST', body: form })
  },
  projectUpload: (file) => {
    const form = new FormData(); form.append('file', file)
    return request('/api/project/upload', { method: 'POST', body: form })
  },
  repairLoop: (payload) => request('/api/repair-loop', { method: 'POST', body: JSON.stringify(payload) }),
  fix: (payload) => request('/api/fix', { method: 'POST', body: JSON.stringify(payload) }),
  format: (payload) => request('/api/format', { method: 'POST', body: JSON.stringify(payload) }),
  explain: (payload) => request('/api/explain', { method: 'POST', body: JSON.stringify(payload) }),
  feedback: (payload) => request('/api/feedback', { method: 'POST', body: JSON.stringify(payload) }),
  pendingFeedback: () => request('/api/feedback?reviewed=false'),
  feedbackReviewed: () => request('/api/feedback?reviewed=true'),
  reviewFeedback: (id, decision, comment) => request(`/api/feedback/${id}/review`, { method: 'POST', body: JSON.stringify({ decision, comment: comment || null }) }),
  dashboard: () => request('/api/dashboard/summary'),
  history: (params = {}) => request(`/api/history?${new URLSearchParams(params)}`),
  analysis: (id) => request(`/api/history/${id}`),
  models: () => request('/api/models'),
  datasets: () => request('/api/datasets'),
  datasetSamples: (slug) => request(`/api/datasets/${slug}/samples`),
  prepareDataset: (slug) => request(`/api/datasets/${slug}/prepare`, { method: 'POST' }),
  metrics: () => request('/api/metrics'),
  train: (payload) => request('/api/train', { method: 'POST', body: JSON.stringify(payload) }),
  trainingStatus: (id) => request(`/api/train/status${id ? `?training_id=${id}` : ''}`),
}

async function downloadFile(path, filename) {
  const response = await fetch(`${API_BASE}${path}`, { headers: authHeaders() })
  if (!response.ok) {
    const contentType = response.headers.get('content-type') || ''
    const body = contentType.includes('application/json') ? await response.json() : await response.text()
    const detail = typeof body === 'object' ? body.detail : body
    throw new Error(typeof detail === 'string' ? detail : `Download failed (${response.status})`)
  }
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a'); anchor.href = url; anchor.download = filename; anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function downloadJson(data, filename) {
  downloadText(JSON.stringify(data, null, 2), filename, 'application/json')
}

export function downloadAnalysisMarkdown(id) {
  return downloadFile(`/api/history/${id}/report.md`, `debugmind-report-${id.slice(0, 8)}.md`)
}

export function downloadAnalysisPdf(id) {
  return downloadFile(`/api/history/${id}/report.pdf`, `debugmind-report-${id.slice(0, 8)}.pdf`)
}

export function downloadHistoryCsv(params = {}) {
  const query = Object.fromEntries(Object.entries(params).filter(([, value]) => value !== '' && value != null))
  return downloadFile(`/api/history/export.csv?${new URLSearchParams(query)}`, 'debugmind-history.csv')
}

export function downloadText(text, filename, type = 'text/plain') {
  const url = URL.createObjectURL(new Blob([text], { type }))
  const anchor = document.createElement('a'); anchor.href = url; anchor.download = filename; anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
