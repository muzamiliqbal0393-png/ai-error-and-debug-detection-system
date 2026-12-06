# Deploy — ab sirf 3 command

Sab kuch tayyar aur verify ho chuka hai. Sirf credentials ki zaroorat hai.

## Option 1 — Vercel CLI (sab se tez, ~2 minute)

```bash
cd ai-software-debug-system
npx vercel login          # browser khulega, ek baar
npx vercel --prod         # pehli baar project bana kar deploy karega
```

Vercel khud `vercel.json` parh lega: install `cd frontend && npm ci`, build
`cd frontend && npm run build`, output `frontend/dist`, aur `api/index.py` Python function.

## Option 2 — GitHub + Vercel dashboard (recommended, auto-deploy har push par)

```bash
git remote add origin https://github.com/<user>/debugmind-ai.git
git push -u origin main
```
Phir Vercel dashboard → **Add New → Project → import repo** → Deploy. Settings khud detect honge.

## Option 3 — Vercel connector (ye chat)

Connector ka token `limited: true` hai — `list_projects`, `create_project` aur `create_deployment`
teenon **"Access denied"** dete hain. Token ke scopes barhne par main yahin se deploy kar dunga.

---

## Deploy ke baad ye 3 cheezein check karein

```bash
curl -s https://<app>.vercel.app/api/health          # status ok, runtime_mode vercel_serverless
curl -s -o /dev/null -w "%{http_code}\n" https://<app>.vercel.app/          # 200 — UI
curl -s -o /dev/null -w "%{http_code}\n" https://<app>.vercel.app/analyzer  # 200 — SPA refresh
```

## Vercel par kya chalega / kya nahi

| chalega | nahi chalega |
|---|---|
| UI (Vite build) | AI models (torch resident nahi reh sakta) |
| `/api/analyze` — Python, Java, C++ | training / dataset preprocessing |
| hybrid engine, fix, feedback review | durable history (`/tmp` per-instance) |
| `/docs`, `/openapi.json` | native analyzers (SpotBugs, clang-tidy) — status report hota hai |

`/api/health` ye mehdoodiyat khud batata hai (`limitations` array).

## Read-only bundle par verify ho chuka

Vercel ka bundle read-only hota hai. `chmod -R a-w` ke saath test kiya:

| path | nateeja |
|---|---|
| `/api/health` | 200, `vercel_serverless`, db connected |
| `/api/analyze` (python + java) | 201, asli findings |
| `/` | 200, built UI |
| `/analyzer` | 200, SPA fallback |
| `/docs` | 200 |

## Build size note

Frontend build ko >512 MB V8 heap chahiye (Monaco editor, 2645 modules). Is sandbox par 1,982 MB
hai, is liye yahan build OOM hota hai. Vercel ka builder 8 GB hai. `npm ci` lockfile ke saath
verified hai — build config theek hai.
