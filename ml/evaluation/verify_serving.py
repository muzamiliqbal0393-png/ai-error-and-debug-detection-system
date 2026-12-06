"""End-to-end check that the shipped backend really uses the trained checkpoints.

Run from the repo root:
    DEBUG_AI_ENABLED=true \
    DEBUG_CODEBERT_CHECKPOINT=ml/checkpoints/codebert-v7/adapter \
    DEBUG_CODET5_CHECKPOINT=ml/checkpoints/codet5-v7/adapter \
    python3 ml/evaluation/verify_serving.py

It prints `checkpoint_kind` for each model (which is how the LoRA-vs-base confusion was found:
the adapter directory used to be loaded as a plain seq2seq model, so the base weights answered),
then runs one real classification and one real repair through `app.services.ai_runtime`.
"""

import os, sys, json
os.environ.update({
    "DEBUG_AI_ENABLED": "true",
    "DEBUG_CODEBERT_CHECKPOINT": "ml/checkpoints/codebert-v7/adapter",
    "DEBUG_CODET5_CHECKPOINT": "ml/checkpoints/codet5-v7/adapter",
})
sys.path.insert(0, "backend")
from app.services.ai_runtime import get_runtime
rt = get_runtime()
status = rt.status()
print("mode:", status["mode"])
for name, entry in status["models"].items():
    print(f"  {name:10} state={entry['state']:<14} kind={entry.get('checkpoint_kind')}")

buggy = '''def average(values):
    total = 0
    for value in values:
        total += value
    return total / len(values)


print(average([]))
'''
preds = rt.classify([buggy])
print("\nclassify:", json.dumps(preds, indent=1) if preds else None)

class F:  # minimal finding stand-in
    category, description, reason, suggestion = "runtime", "division by zero when the list is empty", "len([]) == 0", "guard the empty case"
    severity, line = "high", 6

fixed = rt.repair(buggy, "python", F())
print("\nrepair output:\n", fixed)
print("\nrepair is None?", fixed is None)
