import * as vscode from 'vscode';
import * as http from 'http';
import * as https from 'https';
import { URL } from 'url';

/** One finding exactly as the FastAPI backend returns it. */
export interface Finding {
  id?: string;
  fingerprint?: string;
  category: string;
  severity: string;
  line: number;
  column?: number | null;
  end_line?: number | null;
  code?: string;
  description: string;
  reason?: string;
  suggestion?: string;
  source?: string;
  confidence?: number;
  metadata?: Record<string, unknown> | null;
  corrected_code?: string | null;
  fix_source?: string | null;
  explanation?: {
    in_plain_words?: string;
    why_it_is_wrong?: string;
    what_to_change?: string;
    severity_reason?: string;
    example?: { code?: string; comment?: string } | null;
  } | null;
}

export interface AnalyzeResponse {
  id: string;
  language: string;
  status: string;
  duration_ms?: number;
  summary?: Record<string, unknown>;
  model_status?: unknown;
  findings: Finding[];
}

/** Error carrying enough context that the user can act on it. */
export class DebugMindError extends Error {
  constructor(message: string, readonly hint: string, readonly kind:
    'unreachable' | 'timeout' | 'auth' | 'rejected' | 'bad-response' | 'config') {
    super(message);
    this.name = 'DebugMindError';
  }
}

/** Language id the backend understands, or null when the file is not supported. */
export function backendLanguage(languageId: string, fileName: string): string | null {
  const lower = fileName.toLowerCase();
  if (languageId === 'python' || lower.endsWith('.py') || lower.endsWith('.pyw')) { return 'python'; }
  if (languageId === 'java' || lower.endsWith('.java')) { return 'java'; }
  if (['cpp', 'c', 'objective-c', 'objective-cpp'].includes(languageId) ||
      /\.(cpp|cc|cxx|c\+\+|hpp|hh|hxx)$/.test(lower)) { return 'cpp'; }
  return null;
}

function settings() {
  const config = vscode.workspace.getConfiguration('debugmind');
  return {
    apiUrl: (config.get<string>('apiUrl') || '').replace(/\/+$/, ''),
    token: config.get<string>('apiToken') || '',
    timeoutMs: config.get<number>('timeoutMs') || 45000,
    includeAi: config.get<boolean>('includeAi') !== false,
  };
}

interface HttpResult { status: number; body: string }

/**
 * Minimal HTTP client. Node's http/https is used instead of fetch so the extension
 * works on the oldest VS Code version it declares (1.85 ships Node 18, but keeping
 * this dependency-free avoids a bundler and works everywhere).
 */
export function requestJson(
  method: 'GET' | 'POST',
  url: string,
  token: string,
  timeoutMs: number,
  payload?: unknown
): Promise<HttpResult> {
  return new Promise((resolve, reject) => {
    let parsed: URL;
    try {
      parsed = new URL(url);
    } catch {
      reject(new DebugMindError(
        `The API URL is not a valid URL: ${url}`,
        'Set "debugmind.apiUrl" to something like http://127.0.0.1:8000',
        'config'));
      return;
    }
    if (!['http:', 'https:'].includes(parsed.protocol)) {
      reject(new DebugMindError(`Unsupported protocol ${parsed.protocol}`,
        'Use an http:// or https:// URL.', 'config'));
      return;
    }

    const body = payload === undefined ? undefined : Buffer.from(JSON.stringify(payload), 'utf8');
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (body) {
      headers['Content-Type'] = 'application/json';
      headers['Content-Length'] = String(body.length);
    }
    if (token) { headers.Authorization = `Bearer ${token}`; }

    const transport = parsed.protocol === 'https:' ? https : http;
    const req = transport.request(
      { method, hostname: parsed.hostname, port: parsed.port, path: parsed.pathname + parsed.search, headers },
      (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (chunk: Buffer) => chunks.push(chunk));
        res.on('end', () => resolve({ status: res.statusCode || 0, body: Buffer.concat(chunks).toString('utf8') }));
      }
    );

    req.setTimeout(timeoutMs, () => {
      req.destroy(new DebugMindError(
        `The backend did not answer within ${Math.round(timeoutMs / 1000)}s.`,
        'A cold serverless backend can take ~10s. Raise "debugmind.timeoutMs" or try again.',
        'timeout'));
    });

    req.on('error', (error: NodeJS.ErrnoException) => {
      if (error instanceof DebugMindError) { reject(error); return; }
      const where = `${parsed.protocol}//${parsed.host}`;
      if (error.code === 'ECONNREFUSED') {
        reject(new DebugMindError(`No server is listening at ${where}.`,
          'Start the backend: cd backend && uvicorn app.main:app --port 8000', 'unreachable'));
      } else if (error.code === 'ENOTFOUND') {
        reject(new DebugMindError(`Host not found: ${parsed.hostname}.`,
          'Check the URL in "debugmind.apiUrl" and your network connection.', 'unreachable'));
      } else if (error.code === 'CERT_HAS_EXPIRED' || error.code === 'DEPTH_ZERO_SELF_SIGNED_CERT') {
        reject(new DebugMindError(`TLS error talking to ${where}: ${error.message}`,
          'Use https:// with a valid certificate, or http:// on localhost.', 'unreachable'));
      } else {
        reject(new DebugMindError(`Could not reach ${where}: ${error.message}`,
          'Verify the backend is running and the URL is correct.', 'unreachable'));
      }
    });

    if (body) { req.write(body); }
    req.end();
  });
}

/** POST /api/analyze and turn every failure mode into an actionable error. */
export async function analyze(
  code: string,
  language: string,
  filename: string
): Promise<AnalyzeResponse> {
  const { apiUrl, token, timeoutMs, includeAi } = settings();
  if (!apiUrl) {
    throw new DebugMindError('No API URL configured.',
      'Set "debugmind.apiUrl" in Settings (default http://127.0.0.1:8000).', 'config');
  }

  const result = await requestJson('POST', `${apiUrl}/api/analyze`, token, timeoutMs, {
    code,
    language,
    filename,
    include_ai: includeAi,
    // The extension never asks the backend to execute the file.
    execute_evidence: false,
    verify_fixes: true,
  });

  if (result.status === 401 || result.status === 403) {
    throw new DebugMindError('The backend rejected the request as unauthorised.',
      'Set "debugmind.apiToken" to a valid token, or run the backend with DEBUG_AUTH_ENABLED=false.', 'auth');
  }
  if (result.status === 413) {
    throw new DebugMindError('The file is larger than the backend allows.',
      'Analyze a smaller file, or raise DEBUG_MAX_SOURCE_CHARS on the backend.', 'rejected');
  }
  if (result.status === 429) {
    throw new DebugMindError('The backend is rate limiting requests.',
      'Wait a few seconds and run the command again.', 'rejected');
  }
  if (result.status >= 400) {
    let detail = result.body.slice(0, 400);
    try {
      const parsed = JSON.parse(result.body);
      detail = typeof parsed.detail === 'string' ? parsed.detail : JSON.stringify(parsed.detail ?? parsed);
    } catch { /* keep the raw body */ }
    throw new DebugMindError(`The backend rejected the request (HTTP ${result.status}): ${detail}`,
      'This is a validation error from the API, not a bug in the extension.', 'rejected');
  }

  let parsed: AnalyzeResponse;
  try {
    parsed = JSON.parse(result.body) as AnalyzeResponse;
  } catch {
    throw new DebugMindError('The backend returned a response that is not JSON.',
      `Usually this means the URL points at the frontend instead of the API. First 200 characters: ${result.body.slice(0, 200)}`,
      'bad-response');
  }
  if (!Array.isArray(parsed.findings)) {
    throw new DebugMindError('The backend response has no "findings" array.',
      'Check that "debugmind.apiUrl" points at the FastAPI backend.', 'bad-response');
  }
  return parsed;
}

/** One line summary of the deployment's diagnostic tools, for status messages. */
export function summariseTools(response: AnalyzeResponse): string {
  const summary = response.summary as Record<string, unknown> | undefined;
  const mode = summary?.['analysis_mode'];
  const ai = summary?.['ai_contributed'];
  const parts = [typeof mode === 'string' ? mode : 'static'];
  if (ai === false) { parts.push('AI model not contributing'); }
  return parts.join(' · ');
}
