@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment missing. Run: python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt scikit-learn
  pause
  exit /b 1
)
set "PYTHONPATH=%~dp0;%~dp0backend"
if exist "ml\checkpoints\security-twin-tfidf.pkl" set "DEBUG_SECURITY_TWIN_CHECKPOINT=ml\checkpoints\security-twin-tfidf.pkl"
if exist "ml\checkpoints\security-3lang-tfidf.pkl" (
  set "DEBUG_SECURITY_3LANG_CHECKPOINT=ml\checkpoints\security-3lang-tfidf.pkl"
  set "DEBUG_AI_ENABLED=true"
)
if exist "ml\checkpoints\defect-3lang-tfidf.pkl" (
  set "DEBUG_DEFECT_3LANG_CHECKPOINT=ml\checkpoints\defect-3lang-tfidf.pkl"
  set "DEBUG_AI_ENABLED=true"
)
if exist "ml\checkpoints\codebert-v14\adapter\adapter_model.safetensors" set "DEBUG_CODEBERT_CHECKPOINT=ml\checkpoints\codebert-v14\adapter"
if exist "ml\checkpoints\codet5-v7\adapter\adapter_model.safetensors" set "DEBUG_CODET5_CHECKPOINT=ml\checkpoints\codet5-v7\adapter"
if exist "frontend\dist\index.html" set "DEBUG_FRONTEND_DIST_DIR=%~dp0frontend\dist"

start "DebugMind API" cmd /k ".venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000"
if exist "frontend\node_modules" (
  start "DebugMind UI" cmd /k "cd /d %~dp0frontend && npm run dev"
  timeout /t 4 /nobreak >nul
  start "" http://localhost:5173
) else (
  echo Note: frontend\node_modules not present. API docs available at http://127.0.0.1:8000/docs
  timeout /t 3 /nobreak >nul
  start "" http://127.0.0.1:8000/docs
)
endlocal
