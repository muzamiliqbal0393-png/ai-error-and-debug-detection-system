"""Free Serverless PyTorch ML Worker for DebugMind AI on Modal (https://modal.com).

Hosts CodeBERT LoRA (codebert-v14), CodeT5 LoRA (codet5-v7), and Qwen2.5-Coder-0.5B-Instruct
inside a high-RAM serverless container ($0/mo Starter + $30/mo free compute credits, scales to 0).

Deploy steps (no credit card required on Modal Starter plan):
  1. pip install modal
  2. modal token new
  3. modal deploy ml/deploy_modal_ml.py
  4. Set DEBUG_ML_REMOTE_URL=<returned .modal.run URL> in Render Environment Variables
"""
from __future__ import annotations

from pathlib import Path
import modal

ROOT = Path(__file__).resolve().parents[1]
CODEBERT_LOCAL = ROOT / "ml" / "checkpoints" / "codebert-v14" / "adapter"
CODET5_LOCAL = ROOT / "ml" / "checkpoints" / "codet5-v7" / "adapter"
EXPLAINER_ID = "Qwen/Qwen2.5-Coder-0.5B-Instruct"


def _precache_base_models():
    from transformers import (
        AutoModelForCausalLM,
        AutoModelForSeq2SeqLM,
        AutoModelForSequenceClassification,
        AutoTokenizer,
    )

    for model_id, cls in (
        ("microsoft/codebert-base", AutoModelForSequenceClassification),
        ("Salesforce/codet5-small", AutoModelForSeq2SeqLM),
        (EXPLAINER_ID, AutoModelForCausalLM),
    ):
        AutoTokenizer.from_pretrained(model_id)
        if cls is AutoModelForSequenceClassification:
            cls.from_pretrained(model_id, num_labels=5)
        else:
            cls.from_pretrained(model_id)


image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("torch==2.5.1", index_url="https://download.pytorch.org/whl/cpu")
    .pip_install(
        "transformers>=4.46.0",
        "peft>=0.13.0",
        "accelerate>=1.0.0",
        "safetensors>=0.4.5",
        "sentencepiece>=0.2.0",
        "fastapi[standard]>=0.115.0",
    )
    .run_function(_precache_base_models)
    .add_local_dir(str(CODEBERT_LOCAL), remote_path="/checkpoints/codebert-v14/adapter")
    .add_local_dir(str(CODET5_LOCAL), remote_path="/checkpoints/codet5-v7/adapter")
)

app = modal.App("debugmind-ml-worker", image=image)


@app.cls(cpu=4.0, memory=8192, scaledown_window=180)
class DebugMindMLWorker:
    @modal.enter()
    def load(self):
        import json
        import torch
        from peft import PeftModel
        from transformers import (
            AutoModelForCausalLM,
            AutoModelForSeq2SeqLM,
            AutoModelForSequenceClassification,
            AutoTokenizer,
        )

        self.torch = torch
        self.device = "cuda" if torch.cuda.is_available() else "cpu"

        # 1. CodeBERT LoRA (codebert-v14)
        cb_dir = Path("/checkpoints/codebert-v14/adapter")
        label_map = json.loads((cb_dir / "label_map.json").read_text())
        self.cb_labels = {int(k): v for k, v in label_map.items()}
        self.cb_tokenizer = AutoTokenizer.from_pretrained(str(cb_dir))
        cb_base_id = json.loads((cb_dir / "adapter_config.json").read_text())["base_model_name_or_path"]
        cb_base = AutoModelForSequenceClassification.from_pretrained(cb_base_id, num_labels=len(self.cb_labels))
        self.cb_model = PeftModel.from_pretrained(cb_base, str(cb_dir)).to(self.device).eval()

        # 2. CodeT5 LoRA (codet5-v7)
        t5_dir = Path("/checkpoints/codet5-v7/adapter")
        self.t5_tokenizer = AutoTokenizer.from_pretrained(str(t5_dir))
        t5_base_id = json.loads((t5_dir / "adapter_config.json").read_text())["base_model_name_or_path"]
        t5_base = AutoModelForSeq2SeqLM.from_pretrained(t5_base_id)
        self.t5_model = PeftModel.from_pretrained(t5_base, str(t5_dir)).to(self.device).eval()

        # 3. Explainer (Qwen2.5-Coder-0.5B-Instruct)
        self.exp_tokenizer = AutoTokenizer.from_pretrained(EXPLAINER_ID)
        self.exp_model = AutoModelForCausalLM.from_pretrained(EXPLAINER_ID).to(self.device).eval()

    @modal.asgi_app()
    def web(self):
        from fastapi import FastAPI
        from pydantic import BaseModel

        api = FastAPI(title="DebugMind ML Worker")

        class ClassifyReq(BaseModel):
            texts: list[str]
            language: str = "auto"

        class RepairReq(BaseModel):
            source: str
            language: str = "python"
            finding: dict = {}

        class ExplainReq(BaseModel):
            source: str
            language: str = "python"
            finding: dict = {}

        @api.get("/health")
        def health():
            return {
                "status": "ok",
                "device": self.device,
                "models": {
                    "codebert": "codebert-v14 (LoRA on microsoft/codebert-base)",
                    "codet5": "codet5-v7 (LoRA on Salesforce/codet5-small)",
                    "explainer": EXPLAINER_ID,
                },
            }

        @api.post("/classify")
        def classify(req: ClassifyReq):
            encoded = self.cb_tokenizer(
                req.texts, truncation=True, max_length=128, padding=True, return_tensors="pt"
            ).to(self.device)
            with self.torch.no_grad():
                logits = self.cb_model(**encoded).logits
                probs = self.torch.softmax(logits, dim=-1).cpu()
            preds = []
            for p in probs:
                preds.append({
                    "label": self.cb_labels[int(p.argmax())],
                    "confidence": float(p.max()),
                    "probabilities": {self.cb_labels[i]: float(p[i]) for i in range(len(self.cb_labels))},
                    "source": "codebert-v14:modal",
                })
            return {"predictions": preds, "checkpoint_kind": "remote codebert-v14 LoRA"}

        @api.post("/repair")
        def repair(req: RepairReq):
            prompt = f"repair {req.language}: {req.source}"
            encoded = self.t5_tokenizer(prompt, truncation=True, max_length=512, return_tensors="pt").to(self.device)
            with self.torch.no_grad():
                out = self.t5_model.generate(
                    **encoded, max_new_tokens=512, num_beams=4, num_return_sequences=4, early_stopping=True
                )
            fixed = ""
            for seq in out:
                cand = self.t5_tokenizer.decode(seq, skip_special_tokens=True)
                if cand.strip() and cand.strip() != req.source.strip():
                    fixed = cand
                    break
            if not fixed and len(out):
                fixed = self.t5_tokenizer.decode(out[0], skip_special_tokens=True)
            return {"fixed_code": fixed, "checkpoint_kind": "remote codet5-v7 LoRA"}

        @api.post("/explain")
        def explain(req: ExplainReq):
            f = req.finding or {}
            system = (
                "You are a debugging tutor. Use ONLY the finding supplied by the static analyzer. "
                "Reply in four short lines: WHY, WHERE, FIX, EXAMPLE."
            )
            user = (
                f"Language: {req.language}\nCategory: {f.get('category','')}\nLine: {f.get('line', 1)}\n"
                f"Description: {f.get('description','')}\nReason: {f.get('reason','')}\n"
                f"Suggestion: {f.get('suggestion','')}\nCode:\n{req.source[:4000]}\n"
            )
            if hasattr(self.exp_tokenizer, "apply_chat_template"):
                prompt = self.exp_tokenizer.apply_chat_template(
                    [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    tokenize=False,
                    add_generation_prompt=True,
                )
            else:
                prompt = f"{system}\n\n{user}\n"
            enc = self.exp_tokenizer(prompt, truncation=True, max_length=768, return_tensors="pt").to(self.device)
            with self.torch.no_grad():
                out = self.exp_model.generate(
                    input_ids=enc["input_ids"],
                    attention_mask=enc["attention_mask"],
                    max_new_tokens=160,
                    do_sample=False,
                    pad_token_id=self.exp_tokenizer.eos_token_id,
                )
            text = self.exp_tokenizer.decode(out[0][enc["input_ids"].shape[1]:], skip_special_tokens=True).strip()
            return {
                "explanation": text or f"{f.get('reason','')} {f.get('suggestion','')}",
                "source": f"remote_model:{EXPLAINER_ID}",
                "model_generated": bool(text),
                "model": EXPLAINER_ID,
            }

        return api
