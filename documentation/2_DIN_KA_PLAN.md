# 2 din ka plan → **Din 1 mukammal**

**Date:** 2026-11-07 · **HEAD:** `865532d` · **Branch:** `main`
**Halat:** project **ek URL par chal raha hai**, asli browser mein verify kiya gaya.

---

## 1. Aaj kya hua (naapa hua, guess nahi)

| # | kaam | nateeja |
|---|---|---|
| 1 | **Rollback ka damage record** | doosri baar rollback; commits + `corpus_v7` + `repair_v7` + v7 adapters gaye. Backup script `SAFE_BACKUP.sh` ab mojood |
| 2 | **Ek URL par poora app** | `DEBUG_FRONTEND_DIST_DIR` → API hi UI serve karta hai. `scripts/run_local.sh` ek command |
| 3 | **Missing dependency pakri** | `tree-sitter*` `requirements.txt` mein nahi tha → fresh install par Java/C++ kuch nahi deta tha |
| 4 | **Catch-all route ka bug** | `/api/health` nigal raha tha; ab aakhri statement hai + test pin karta hai |
| 5 | **Galat fix-snippet ka bug** | `"eval"` **"evaluates"** ke andar match ho raha tha → `items[0]` par `ast.literal_eval` dikh raha tha |
| 6 | **Language mismatch** | Java snippet Python finding ke neeche aa sakta tha; ab har example apni zaban declare karta hai |
| 7 | **Browser harness theek** | `get_browser_deps.py` 3 jagah toota tha (hard-coded path + galat `.deb` chunna) |

## 2. Ab kya chal raha hai — verified

| cheez | sabooot |
|---|---|
| backend tests | **232 passed, 14 skipped** (84 s) |
| frontend build | clean, 9.8 s |
| **asli browser** (chrome-headless-shell 131) | landing → Launch workspace → `/analyzer` → paste → report; **0 console errors** |
| **detection, 3 zabanein** | **8/8** cases (py runtime/logic/security, java runtime, cpp bounds/null) 7.1 s mein |
| fix + feedback loop | fix deterministic → feedback stored → reviewer approve → `eligible_for_training: true` |
| layout | 1440 / 1280 / 1024 / 390 px — **koi horizontal overflow nahi** |
| path traversal | `/../secret.txt` blocked, leak **0** |

Ek hi URL par: UI `/`, assets `/assets/*`, API `/api/*`, docs `/docs`, deep routes SPA fallback.

## 3. Chalane ka tareeqa

```bash
./scripts/run_local.sh          # dependencies + build + serve, idempotent
# phir: http://127.0.0.1:8000
```

Pehli baar `npm install` aur `npm run build` chalenge; dobara chalane par skip ho jate hain.

## 4. Jo aaj **nahi** ho saka — sach

| cheez | wajah |
|---|---|
| **Vercel deploy** | Vercel connector ne `list_projects` par **"Access denied"** diya — token ke permissions/scopes kam hain |
| **GitHub push** | koi GitHub token nahi diya gaya; `gh` CLI bhi install nahi |
| **v7 checkpoint wapas** | rollback mein weights gaye; retrain **~2-3 ghante** chahiye (GPU nahi hai) |

Deploy ke liye sirf **push** karna baqi hai: `vercel.json` + `.vercelignore` mojood hain aur
serverless entrypoint (`api/index.py`) locally verify ho chuka hai — `/api/health` 200, `/api/analyze`
asli finding deta hai, AI honestly disabled.

## 5. Din 2 ke liye (agar mile)

| option | waqt | faida |
|---|---|---|
| **A. CodeBERT dobara train** | 3 gh | R1 ke numbers wapas honest ho jayenge (artifact disk par) |
| B. repair (R2-g) | 6+ gh | mashkook — v7c ne prove kiya data ka masla hai |
| C. deploy | 30 min | bas aap ka token chahiye |

**Sifarish: A**, magar C sab se sasta hai agar aap token de dein.

## 6. Jo 2 din mein bhi nahi hoga (report mein aise hi likhna)

| item | sabooot |
|---|---|
| R3-a StarCoder2 | 3B model, host `MemTotal 1,982 MB` → naapa hua OOM |
| R3-b AI explanation | prompt experiment 0/5 → 0/5 sections; bf16 par latency 43–208 s vs timeout 90 s |
| R6-b persistent AI | Vercel par resident model nahi reh sakta |
| R2-g repair quality | strict metric 0.000; objective change chahiye |
