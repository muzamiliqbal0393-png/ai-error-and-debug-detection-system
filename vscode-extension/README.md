# DebugMind AI — VS Code Extension

Find, explain and fix bugs in **Python, Java and C++** without leaving the editor.
The extension is a thin client: all analysis happens on the existing DebugMind FastAPI
backend, so the rules, the fix engine and the model status are exactly the ones the web
application uses.

> The extension **never executes your code**. It sends the file text, requests static
> analysis only (`execute_evidence: false`), and receives findings back.

---

## What it does

| Command | What happens |
|---|---|
| **DebugMind: Analyze Current File** | Uploads the open file, shows every finding as a VS Code diagnostic |
| **DebugMind: Preview and Apply Fix at Cursor** | Opens a side-by-side diff, then applies the patch only if you press **Apply** |
| **DebugMind: Check API Connection** | Calls `/api/health` and reports database + model status |
| **DebugMind: Clear Diagnostics** | Removes markers and cached findings for the workspace |

Each diagnostic carries:

- the **category** (syntax / runtime / logic / security) in the source label
- the **severity** (critical + high → error, medium → warning, low → information)
- the **line** (and column when the backend supplies one)
- the **plain-language explanation**, why it is wrong, and the suggested change
- a hint when a **compile-verified patch** is available

---

## Requirements

- VS Code 1.85 or newer
- A running DebugMind backend (local or deployed)

## Installation

### From a folder (development)

```bash
cd vscode-extension
npm install
npm run compile
```

Then either:

**A. Run it in the Extension Development Host**

1. Open the `vscode-extension` folder in VS Code
2. Press **F5** — a second VS Code window opens with the extension loaded

**B. Build a `.vsix` and install it permanently**

```bash
npm install -g @vscode/vsce
vsce package                 # produces debugmind-ai-1.0.0.vsix
code --install-extension debugmind-ai-1.0.0.vsix
```

Or in the UI: **Extensions → … → Install from VSIX…**

---

## Configuration

Open **Settings** and search for `debugmind`:

| Setting | Default | Meaning |
|---|---|---|
| `debugmind.apiUrl` | `http://127.0.0.1:8000` | Base URL of the FastAPI backend, no trailing slash |
| `debugmind.apiToken` | *(empty)* | Bearer token — only needed when the backend runs with `DEBUG_AUTH_ENABLED=true` |
| `debugmind.timeoutMs` | `45000` | Request timeout. Serverless cold starts take ~10 s |
| `debugmind.includeAi` | `true` | Ask for AI classification when a checkpoint is actually loaded |

### Pointing at the deployed backend

```json
{
  "debugmind.apiUrl": "https://debugmind-ai-api.vercel.app",
  "debugmind.timeoutMs": 60000
}
```

### Running the backend locally

```bash
cd backend
PYTHONPATH=. uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Always use **Check API Connection** first — it distinguishes "backend not running" from
"backend running but this endpoint failed".

---

## Common errors and what they mean

The extension turns every failure into a message you can act on:

| Message | Cause | Fix |
|---|---|---|
| *No server is listening at http://…* | Backend not started, or wrong port | Start uvicorn, or change `debugmind.apiUrl` |
| *The backend rejected the request as unauthorised* | `DEBUG_AUTH_ENABLED=true` without a token | Set `debugmind.apiToken` |
| *The backend returned a response that is not JSON* | URL points at the **frontend**, not the API | Use the API host (`…-api.…`), not the site host |
| *The backend did not answer within 45 s* | Cold serverless start | Raise `debugmind.timeoutMs` and retry |
| *The file is larger than the backend allows* | `DEBUG_MAX_SOURCE_CHARS` exceeded | Analyze a smaller file |
| *No verified patch is available* | The fix engine refuses to offer a patch that would not parse | Read the suggestion text instead |

The **DebugMind AI** output channel (View → Output) logs every request, the backend's
`model_status`, and each finding — useful when reporting a problem.

---

## How fixes are applied

1. Analysis caches every finding that carries a `corrected_code`
2. **Preview and Apply Fix** sorts them by distance from your cursor
3. A **read-only diff** opens: your file on the left, the patch on the right
4. A modal asks **Apply** or **Reject**
5. Only `Apply` writes to disk — via a single `WorkspaceEdit`

A patch is only offered when the backend verified it (it re-parses or re-compiles the
patched source). If verification failed, the finding still appears as a diagnostic but
there is no patch to apply. That behaviour is deliberate: an unverified generated patch
must never reach your file automatically.

---

## What is not implemented

- No inline code lenses, no "fix all" batch apply — one finding at a time, on purpose
- No telemetry, no background upload: analysis runs only on command
- Re-analyze on save is available but **off by default** (it costs a request per save)

---

## Verified behaviour

`npm run smoke` (requires the backend on `127.0.0.1:8000`) exercises the real client
code — no mocked HTTP:

```
15 passed, 0 failed
```

It checks language mapping for `.py/.java/.cpp/.c/.hpp`, a real `/api/analyze` call per
language, that findings carry severity + category + line + plain explanation, that a
patch is offered for a real defect, that **clean code returns zero findings**, and that
a refused connection, a 404 and a malformed URL each produce an actionable
`DebugMindError` rather than a crash.
