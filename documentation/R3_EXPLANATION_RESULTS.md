# R3 — AI-generated debugging explanations: actual results

Date: 2026-11-07 · R1, R2 ke baad

---

## 0. Requirement substitution — pehle ye parhna zaroori hai

Master prompt ki requirement **StarCoder2** thi (`bigcode/starcoder2-3b`). Ye host
(1,982 MB RAM) usay **nahi chala sakta**. Ye baat user ko pehle batayi gayi thi, aur user ne
"chhota model try karein" choose kiya tha.

Measured evidence (fabricated nahi):

| kya try hua | natija |
|---|---|
| Qwen2.5-Coder-0.5B fp32 | **OOM-killed** — `anon-rss 1,290,532 kB` (`dmesg`: `oom-kill ... total-vm:2887312kB`) |
| Qwen2.5-Coder-0.5B bf16 + `low_cpu_mem_usage` | chal gaya — peak RSS **1,255 MB**, magar **155–330 s per explanation** |
| StarCoder2-3B | try hi nahi kiya — bf16 mein bhi ~6 GB chahiye, host 2 GB |

Is liye **Code Llama / StarCoder2 kahin bhi claim nahi kiya gaya**. Har explanation response
mein `requirement_note` jata hai jo saaf kehta hai ke original requirement substitute hui hai,
aur `/api/models` ka registry entry `bigcode/starcoder2-3b` ke bajaye jo asal mein serve hota
hai wahi dikhata hai.

## 1. Kya implement hua (`backend/app/services/ai_runtime.py`, `explain()`)

| cheez | pehle | ab |
|---|---|---|
| model load | fp32, size guard nahi | bf16 + `low_cpu_mem_usage`, `DEBUG_EXPLAINER_MAX_PARAM_GB` (default 2.0) — bada checkpoint OOM se pehle saaf error deta hai |
| prompt | free-form ("explain the issue") | finding par **grounded**: category, line, description, reason, suggestion + code; "never invent a symptom the analyzer did not state" |
| timeout | koi nahi | `DEBUG_EXPLAINER_TIMEOUT_SECONDS` (default 90), daemon thread |
| fallback | rule-based | rule-based **barqarar**, ab `reason` ke saath ke timeout hua |
| labelling | `source="starcoder2"` (ghalat) | `source="local_model:<actual dir name>"`, `model_generated`, `model`, `latency_ms`, `requirement_note` |
| chat template | plain text | `apply_chat_template` agar available ho |

**Timeout ka asli bug:** pehla implementation `ThreadPoolExecutor` ke `with` block mein tha.
`with` block exit par worker ka intezaar karta hai, is liye 90 s ka cap hone ke baad bhi request
**330 s** tak atki rahi (measured). Daemon thread se ab 90 s par return hota hai (measured: 90.0 s).

## 2. Measurement — shipped runtime par, 5 probes (har class se ek)

`ml/evaluation/evaluate_explanations.py` → `logs/r3_explanations_model.json`

```
by_mode        : model 2 · timeout 3 · fallback 0
mean_seconds   : model 62.1 · timeout 90.0
all_four_sections (WHY/WHERE/FIX/EXAMPLE): 0/5
labels         : model_generated flag 2/2 model responses · requirement_note 2/2
```

Per probe:

| probe | class | mode | seconds | kya mila |
|---|---|---|---|---|
| py-ok-1 | no_error | model | 69.4 | *"The issue is in the `clamp` function. The condition `if value < low:` should be `if value < low`."* — **fazool, clean code par issue invent kiya** |
| py-syn-1 | syntax | model | 54.7 | *"indentation error at line 1 ... should be 4 spaces, not 2"* — line **ghalat** (finding line 2 thi) |
| py-rt-1 | runtime | timeout | 90.0 | deterministic fallback: *"executes and raises ZeroDivisionError on empty input"* |
| py-log-1 | logic | timeout | 90.0 | deterministic fallback: *"returns 7 for 3x4; the area is 12"* |
| py-sec-1 | security | timeout | 90.0 | deterministic fallback: *"pickle.loads on untrusted input executes arbitrary code"* |

AI disabled mode (`logs/r3_explanations_disabled.json`): 5/5 deterministic fallback, 0.0 s,
`model_generated=false` — yani fallback intact hai aur labelled hai.

## 3. Honest interpretation

- **Model path technically kaam karta hai** (2/5, real generation, sahi labels) magar
  **practically useful nahi**: 62 s average, 90 s cap par 60 % requests timeout, aur jo 2 jawab
  aaye unmein se ek clean code par bug invent kar raha tha, doosre ne ghalat line batayi.
- **0.5B model chalane ka koi model-quality claim nahi** — ye sirf "pipeline live hai aur
  honestly labelled hai" ka evidence hai.
- **Deterministic fallback behtar jawab de raha hai** (specific, line-accurate, instant), is liye
  product ka default behaviour yahi rehna chahiye; AI explanation opt-in ho.

## 4. Acceptance ka faisla — **PARTIALLY COMPLETED**

| criterion | status | evidence |
|---|---|---|
| genuine model loading + inference | **COMPLETED** (StarCoder2 nahi — substitute model) | §0, §2 |
| beginner-friendly explanation (why / affected code / correct solution / short corrected example) | **PARTIALLY** | 2/5 mein model ne jawab diya, 0/5 mein chaar sections nahi aaye |
| timeout handling | **COMPLETED** | 90 s cap, measured 90.0 s wall (330 s bug fix ke baad) |
| memory handling | **COMPLETED** | bf16 + size guard; fp32 OOM ka evidence §0 |
| deterministic fallback barqarar | **COMPLETED** | 5/5 disabled mode, `model_generated=false` |
| AI vs deterministic saaf label | **COMPLETED** | `source`, `model_generated`, `requirement_note` |
| Code Llama claim na karna | **COMPLETED** | kahin claim nahi, registry bhi update |

## 5. Limitations

1. 0.5B model CPU par 60–90 s leta hai — interactive product ke liye unacceptable.
2. Jo explanations aaye wo grounded nahi thay (clean code par issue, ghalat line). Prompt
   grounding ne hallucination kam nahi kiya, sirf format constrain kiya.
3. 3/5 probes timeout hue — inka matlab ye nahi ke model ne ghalat kaha, balke ye ke jawab hi nahi aaya.
4. StarCoder2 requirement **BLOCKED** hai (hardware), substitute implement hua hai.

## 6. Agla qadam

1. GPU ya 8 GB+ host milne par StarCoder2-1B/3B ya Qwen2.5-Coder-1.5B par switch karna; code
   already path-based hai, sirf `DEBUG_STARCODER_MODEL` badalna hoga aur metrics dobara naapne honge.
2. Generation ko `max_new_tokens=96` tak kam karna (grounded 4-line format ke liye kaafi) — isse
   timeout rate girega.
3. Explanation ko *verify* karna: jo line model bataye wo finding ki line se match kare, warna
   fallback return karo. Ye ek deterministic check hai, model par bharosa nahi.
