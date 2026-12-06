# API URL — kahan se milega aur kahan dalna hai

Short answer: **Vercel khud banata hai, aap banate nahi.** API URL = aapke doosre Vercel project
ka production domain. To pehle API project deploy karein, phir uska URL copy karke frontend mein
daalein.

---

## Ye zaroori kyun hai (code se proof)

`frontend/src/services/api.js` line 1:

```js
const API_BASE = import.meta.env.VITE_API_BASE || ''
```

- `VITE_API_BASE` **khaali** → frontend apne hi domain par `/api/...` bhejta hai
- `VITE_API_BASE` **set** → frontend us doosre domain par bhejta hai

Vite env variables **build time** par bundle mein bake ho jate hain. Maine live bundle check kiya:

```
https://debugmind-ai-api.vercel.app   ← live bundle ke andar maujood hai
```

Local `dist/` mein ye nahi tha — kyunki maine build ke waqt env var set nahi kiya tha.

**Nateeja:** URL badalne ke baad frontend ko **redeploy** karna *padta* hai. Sirf env var save
karna kaafi nahi — rebuild hone chahiye.

---

## Step-by-step: API URL kahan se aayega

### 1. Pehle API project deploy karein

Vercel → **Add New → Project** → apna GitHub repo chunein →
**Root Directory: repository root** (khali chhor dein) →
Framework Preset: **Other** →
Deploy.

Vercel `api/index.py` khud dhoond lega (FastAPI entrypoint).

### 2. URL kahan dikhega

Teen jagah, koi bhi:

| Kahan | Kya dikhega |
|---|---|
| Project → **Domains** tab | `debugmind-ai-api.vercel.app` ← **yahi copy karein** |
| Deployment page, upar | `https://debugmind-ai-api-<hash>-<scope>.vercel.app` (preview URL) |
| Deployment logs ke aakhir | `Production: https://...` |

**Stable production URL** lein (jismein hash nahi hota) — wo har deploy par same rehta hai.

> Aapke purane deployment mein ye tha: `https://debugmind-ai-api.vercel.app`
> Naye project ka naam wahi rakhein to URL bhi wahi milega.

### 3. Frontend project mein daalein

Vercel → frontend project → **Settings → Environment Variables**:

```
Key   : VITE_API_BASE
Value : https://debugmind-ai-api.vercel.app
Environments : Production, Preview, Development (teeno tick karein)
```

### 4. Frontend ko REDEPLOY karein

Settings → Deployments → latest → **⋯ → Redeploy** → **"Use existing Build Cache" ko UNTICK**
rakhein.

Cache use karne se purana bundle wapas aa jayega aur URL phir bhi missing hoga.

### 5. API project ke env vars

API project → Settings → Environment Variables:

```
DEBUG_DATABASE_URL = <Neon connection string, purane project se copy karein>
DEBUG_AUTH_ENABLED = false
```

`DEBUG_AI_ENABLED=true` **na** set karein — checkpoints deploy nahi hote, model load nahi hoga.

---

## Verify — 3 commands (guess nahi)

`<api>` aur `<frontend>` apne URLs se badal dein:

```bash
# 1) API zinda hai?
curl -s https://<api>/api/health | head -c 120
#    -> {"status":"ok","database":"..."}

# 2) nayi detection live hai? (expect: 1 finding)
curl -s -X POST https://<api>/api/analyze -H 'Content-Type: application/json' \
  -d '{"code":"public class T { public static int avg(java.util.List<Integer> v){int s=0; for(int x:v) s+=x; return s/v.size();} }","language":"java","filename":"T.java"}'

# 3) frontend bundle mein API URL bake hua? (expect: 1 ya zyada)
curl -s https://<frontend>/assets/index-*.js | grep -c "vercel.app"

# 4) browser mein khol kar Analyze dabayein — DevTools → Network → request
#    ka domain API ka hona chahiye, frontend ka nahi
```

Agar step 3 par `0` aaye → env var bake nahi hua → step 4 (redeploy without cache) dobara karein.

---

## Ek trap jise log miss karte hain

`https://<frontend>/api/health` **200** deta hai lekin wo **HTML** hota hai:

```
<!doctype html><html lang="en">...
```

Ye API nahi hai. `frontend/vercel.json` mein SPA fallback rewrite hai jo har unknown path ko
`index.html` bhej deta hai — is liye 200 milta hai. Isi wajah se frontend ko alag `VITE_API_BASE`
chahiye; same-origin `/api` yahan kaam nahi karta.

**Sirf** `Content-Type: application/json` dekh kar confirm karein ke asli API mila.
