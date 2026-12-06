# Phase 3 — kitna kaam baqi hai (honest estimation)

**Date:** 2026-11-07 · **HEAD:** `b6836a3` · **Branch:** `main`

Ye document sirf aik sawal ka jawab deta hai: **complete hone mein kitna rehta hai.** Har number
ke saath wo asli kaam likha hai jo main ne khud dekha hai — andaaza nahi. Jahan main baat nahi kar
sakta, wahan likha hai "guess nahi".

---

## 1. Score: 41 requirement items

| status | count | matlab |
|---|---|---|
| **COMPLETED** | 38 | measure ho chuka, evidence file majood |
| **PARTIALLY COMPLETED** | 2 | kaam hua, magar acceptance poora nahi |
| **NOT COMPLETED** | 1 | kaam shuru hua, result zero |
| **BLOCKED** | 1 | is hardware par mumkin nahi |
| **total** | 41 | 92.7 % items complete |

**Magar ye percentage dhoka deta hai.** Wazan dekhna zaroori hai: jo 3 items khule hain wo
*feature* nahi, **model quality** ke items hain — aur product mein wahi cheezein user ko dikhti hain
(fix milta hai ya nahi, explanation samajh aati hai ya nahi).

---

## 2. Item-by-item: kaam aur waqt

| # | item | kya baqi hai | kitna kaam | waqt (asli, verify kiya) |
|---|---|---|---|---|
| **R3-b** | beginner explanation | **measure kiya: prompt fix se nahi hota** — 0/5 sections dono prompt par, latency 43-208 s vs 90 s timeout, OOM float32 par | hardware ya chhota model + bara timeout + phir bhi guarantee nahi | **is machine par band nahi** |
| **R3-a** | StarCoder2 | **hardware** — 3B model, host 1,982 MB. CPU par 3B = 6 GB+ weights, swap nahi | sirf machine badalne se | **NOT solvable here** |
| **R2-g** | repair quality | Naya training objective (span-level, ya edit-sequence), naya data pipeline, retrain, re-eval | research-grade change | **2–4 din** |
| **R6-b** | deploy AI backend | `Dockerfile.ml` ready hai; Railway/Fly token + host | credentials + ~2 min build | **2 min** (agar aap dein) |

### R3-b — **machine par band nahi ho sakta** (prompt fix se nahi hota)

Main ne ye **measure kar ke** likha hai, andaaze se nahi. `logs/r3b_prompt_experiment.json`:

| prompt | all-four sections | mean latency | invented identifiers |
|---|---|---|---|
| shipped ("reply in exactly four lines") | **0/5** | 153.2 s | 35 |
| tighter (line-by-line template + "do not invent") | **0/5** | 125.1 s | 40 |

Yani prompt **behtar karne se kuch nahi hota** — sections 0 hi rehte hain aur invented identifiers
barh jate hain. Wajah model ka size hai: 0.5B instruction-tuned model 4-section structured output
follow nahi karta. Misaal (py-ok-3, clean code):
`"counts[word] = counts.get(word, 0) + 1 is incorrect because it tries to add a value to an
existing key, which is not allowed in Python"` — **jo Python mein bilkul jaayaz hai**. Yani model
clean code par bhi confidently ghalat wajah bana raha hai.

Latency ka bhi asli data: **43 s se 208 s** tak (median ~150 s), jab timeout 90 s hai. Is liye
5 mein se 3 timeout hote hain — ye tuning ka masla nahi, 2-core CPU par 0.5B model ka masla hai.

Aur pehle jab main ne ye test float32 mein chalaya to **OOM killer ne process maar diya**
(`anon-rss 1,134,080 kB`); bf16 se chalа. Yani is host par explainer chalana hi memory ke kinare
par hai.

**Fix ke liye kya chahiye (imandaar jawab):**
1. **Zyada RAM/GPU** — 3B model (jo R3 requirement thi) 6 GB+ maangta hai, host 1,982 MB
2. Ya **chhota + chat-tuned model** (jaise Qwen2.5-Coder-1.5B-Instruct) — magar 2-core CPU par
   latency 300 s+ jaayegi, timeout barhana padega, aur 4-section format ki guarantee phir bhi nahi
3. Ya **deterministic explanation** (jo pehle se maujood hai aur har response mein fallback chalta
   hai) ko default karna aur AI explanation ko optional rakhna

**Isliye main R3-b ka waqt "4-8 ghante" nahi keh sakta — ye is machine par solve nahi hota.**
Jo main 2 ghante mein kar sakta hoon: evidence likhna (ho gaya), aur fallback ko default karna.

### R2-g — 2-4 din (sab se bara)

Evidence: strict metric dono languages par **0.000**; v7c (10 epochs, loss 1.56→0.56) ne prove kiya
ke zyada training se copying kam hoti hai magar fix nahi aata, syntax validity **girti** hai.

Wajah data hai: 491 python pairs, median similarity **0.887**, median change **1 line**. Seq2seq ke
liye "input copy karo" hi optimal strategy hai. Do raaste:
1. **Span-level objective** (sirf changed lines predict karo) — data regeneration + naya trainer
2. **Edit-sequence model** — naya approach, CodeT5 se aage

Dono research-grade hain: is host par 1 training run ~1.5 ghante (v7c: 10 epochs / 88 min), aur
kam az kam 3-5 iterations lagenge. **Isliye 2-4 din realistic hai, "1 din" nahi.**

### R3-a — solve nahi hota is machine par

3B params × ~2 bytes (int8) = **6 GB** minimum, host 1,982 MB. Quantized 4-bit bhi ~1.5 GB
weights + activations. Measured OOM already: `anon-rss 1,290,532 kB`.
**Sirf GPU/zyada RAM wali machine se hal hoga. Code complete hai, hardware nahi.**

### R6-b — 2 minute (agar credentials hon)

`backend/Dockerfile.ml` + compose profile `ml` ready hai. Mujhe host token chahiye (Railway/Fly/
Render) — na ho to main deploy nahi kar sakta aur "deployed" nahi keh sakta.

---

## 3. Jo "complete" ke baghair bhi reh jayega (saaf saaf)

Chahe upar wale 4 items band ho jayein, **project 100 % nahi hoga** — ye bhi batana zaroori hai:

1. **Repair model ke bina bhi product kaam karta hai** — deterministic patch engine hi trusted
   fallback hai. Yani R2-g ka na hona *shipping blocker* nahi hai, magar R2 ki acceptance adhoori
   rehti hai.
2. **Probe numbers tuned hain** — 56/56 engine score probe set dekh kar likhe gaye rules ka
   nateeja hai. Independent naap: corpus_v7 test par exact 0.758, third-party code par python-ast
   6 findings / 13,011 lines. **Ye numbers kabhi "100 %" nahi honge kyunki asli code par logic
   bugs ab bhi miss hote hain** (38 logic rows mein se 16).
3. **E2E browser setup sandbox-specific hai** — `scripts/setup_browser_sandbox.sh` se reproduce
   hota hai, magar CI par Playwright ka apna install chahiye hoga (jo wahan chalega).

---

## 4. Bottom line

| sawal | jawab |
|---|---|
| Feature-wise kitna baqi? | **Kuch nahi** — saare 41 items ka code likha ja chuka hai |
| Quality-wise kitna baqi? | **2 model items** (explanation 4–8 gh, repair 2–4 din) + **1 deploy** (credentials) |
| Kya main ise 100 % kar sakta hoon? | **Nahi — aur ab ye naap liya hai.** R3-a + R3-b dono hardware se band (0.5B bhi OOM/latency par), R6-b credentials, R2-g research-grade |
| Agar aap 1 cheez chunein? | **R2-g (repair)** — ye akela item hai jo is machine par 2-4 din mein asli faida de sakta hai. R3-b prompt se theek nahi hota (naap liya) |

**Sab se honest aik line:** project *feature-complete* hai aur *quality-incomplete* hai. Aur ab
masla saaf hai ke **quality ka gap code ka nahi, is machine ka hai**:

- **R3-a + R3-b (explanations)** — 1,982 MB RAM / 2 CPU cores. Measured: float32 par OOM
  (+1.13 GB RSS), bf16 par 43-208 s per explanation jab user 90 s wait karta hai. Prompt badalne se
  0/5 se 0/5 hi rehta hai.
- **R2-g (repair)** — ye **ek hi item** hai jo is machine par solve ho sakta hai, 2-4 din mein
- **R6-b (deploy)** — 2 minute, agar aap host credentials dein

Yani "complete" karne ke liye do cheezein chahiye jo main khud nahi de sakta: **behtar hardware**
(ya R3 ko honestly "deterministic-only" maan lena) aur **deploy credentials**. Code ki taraf se
sirf R2-g baqi hai.
