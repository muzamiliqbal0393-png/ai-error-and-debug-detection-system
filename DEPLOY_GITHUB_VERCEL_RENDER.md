# DebugMind AI — Google Colab + GitHub + Render + Vercel Deployment Guide

## 1. Google Colab par GPU Models Train karna
Repository ke andar tayyar notebook mojood hai:
- `ml/notebooks/DebugMind_Colab_Complete.ipynb`

Steps:
1. Google Colab (`https://colab.research.google.com`) kholein → **Upload notebook** → `ml/notebooks/DebugMind_Colab_Complete.ipynb` select karein.
2. **Runtime → Change runtime type → T4 GPU** (ya L4/A100) chunein.
3. Cell 1 mein apna GitHub repo URL (`GIT_URL`) dein ya project ZIP upload karein.
4. Sab cells run karein:
   - 3-language Security & Defect classifiers (`security-3lang`, `defect-3lang`, `security-twin`)
   - CodeBERT (5-class classifier), CodeT5 (repair), aur optional StarCoder2 LoRA explanation model
   - Automatic verification (`scripts/verify_checkpoints.py` & `scripts/self_audit.py`)
   - Output `debugmind-colab-trained.zip` download kar ke `ml/checkpoints/` mein extract karein.

---

## 2. GitHub par Push karna
Apne computer par Git install hone ke baad project root (`DebugMind-AI/`) mein run karein:
```bash
git init
git add .
git commit -m "DebugMind AI complete exhibition build with 3-lang ML + Render + Vercel configs"
git branch -M main
git remote add origin https://github.com/<YOUR_USERNAME>/debugmind-ai.git
git push -u origin main
```

---

## 3. Render par Backend Live karna (`render.yaml` Blueprint)
`render.yaml` pehle se root mein mojood hai (FastAPI + Python 3.11 + scikit-learn 3-language ML + CORS for Vercel):
1. `https://dashboard.render.com` par login karein.
2. **New + → Blueprint** (ya **Web Service**) → apna GitHub repository connect karein.
3. Render khud `render.yaml` read karega:
   - Build: `pip install --upgrade pip && pip install -r requirements.txt`
   - Start: `PYTHONPATH=.:backend python -m uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - Health check: `/api/health`
   - `DEBUG_AI_ENABLED=true`, `DEBUG_CORS_ORIGIN_REGEX=https://.*\.vercel\.app`, `DEBUG_JWT_SECRET` auto-generated.
4. Agar durable SQLite/PostgreSQL storage chahiye to Render par Postgres add karein aur `DEBUG_DATABASE_URL` env var update karein.
5. Deploy ke baad URL note karein, maslan: `https://debugmind-ai-api.onrender.com`.

Verify:
```bash
curl -s https://debugmind-ai-api.onrender.com/api/health
```

---

## 4. Vercel par Frontend + Demo Live karna
### Option A — Frontend on Vercel + Full ML Backend on Render (Recommended)
1. `https://vercel.com` → **Add New Project** → GitHub repo import karein.
2. **Environment Variables** mein add karein:
   - `VITE_API_BASE` = `https://debugmind-ai-api.onrender.com` *(bina trailing `/` ke)*
   - `NODE_OPTIONS` = `--max-old-space-size=4096`
3. Deploy par click karein! Vercel `vercel.json` ke mutabiq `frontend/dist` build karega aur UI seedha Render API se connect ho jayega (`Authorization` aur `*.vercel.app` CORS backend mein pehle se enabled hain).

### Option B — Single-Origin Vercel Serverless (Static Engine Demo)
Agar `VITE_API_BASE` khali rakhein to Vercel `vercel.json` ke mutabiq UI + `api/index.py` serverless Python API dono Vercel par chalata hai (static AST/Tree-sitter/linters engine ke saath).
