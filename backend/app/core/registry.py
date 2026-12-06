"""Canonical dataset/model registry. Registry entries are metadata, not download claims."""

DATASETS = [
    {
        "slug": "bugsinpy",
        "name": "BugsInPy",
        "source_url": "https://github.com/soarsmu/BugsInPy",
        "languages": ["Python"],
        "description": "Real Python bugs with buggy/fixed revisions and tests.",
        "capabilities": ["classification", "repair"],
        "adapter": "bugsinpy",
        "import_hint": "git clone https://github.com/soarsmu/BugsInPy.git ml/data/raw/BugsInPy",
    },
    {
        "slug": "defects4j",
        "name": "Defects4J",
        "source_url": "https://github.com/rjust/defects4j",
        "languages": ["Java"],
        "description": "Reproducible real-world Java defects from open-source projects.",
        "capabilities": ["classification", "repair"],
        "adapter": "defects4j",
        "import_hint": "git clone https://github.com/rjust/defects4j.git ml/data/raw/defects4j; follow its installation and checkout instructions",
    },
    {
        "slug": "quixbugs",
        "name": "QuixBugs",
        "source_url": "https://github.com/jkoppel/QuixBugs",
        "languages": ["Python", "Java"],
        "description": "Small buggy programs and corresponding corrected programs.",
        "capabilities": ["classification", "repair"],
        "adapter": "quixbugs",
        "import_hint": "git clone https://github.com/jkoppel/QuixBugs.git ml/data/raw/QuixBugs",
    },
    {
        "slug": "juliet",
        "name": "Juliet Test Suite",
        "source_url": "https://samate.nist.gov/SARD/test-suites/112",
        "languages": ["Java", "C++"],
        "description": "NIST SARD synthetic CWE-labeled security test cases.",
        "capabilities": ["classification", "security"],
        "adapter": "juliet",
        "import_hint": "Download Juliet from NIST SARD and extract it under ml/data/raw/Juliet; a NIST account/terms may apply",
    },
    {
        "slug": "codexglue",
        "name": "CodeXGLUE",
        "source_url": "https://github.com/microsoft/CodeXGLUE",
        "languages": ["C", "C++"],
        "description": "Code intelligence benchmark; defect detection supplies function-level labels.",
        "capabilities": ["classification", "security"],
        "adapter": "codexglue",
        "import_hint": "Follow microsoft/CodeXGLUE defect-detection instructions and place JSONL files under ml/data/raw/CodeXGLUE",
    },
    {
        "slug": "devign",
        "name": "Devign",
        "source_url": "https://github.com/epicosy/devign",
        "languages": ["C"],
        "description": "Graph-based vulnerability detection dataset from FFmpeg and QEMU.",
        "capabilities": ["classification", "security"],
        "adapter": "devign",
        "import_hint": "Follow the official Devign repository instructions; place released JSON/JSONL data under ml/data/raw/Devign",
    },
    {
        "slug": "big-vul",
        "name": "Big-Vul",
        "source_url": "https://github.com/ZeoZhang/Big-Vul",
        "languages": ["C", "C++"],
        "description": "CVE-linked C/C++ vulnerability dataset with before/after functions where available.",
        "capabilities": ["classification", "repair", "security"],
        "adapter": "big_vul",
        "import_hint": "Follow the Big-Vul repository instructions and place the released CSV under ml/data/raw/Big-Vul",
    },
    {
        "slug": "manysstubs4j",
        "name": "ManySStuBs4J",
        "source_url": "https://github.com/mast-group/mineSStuBs",
        "languages": ["Java"],
        "description": "Mined single-statement Java bug fixes (SStuBs).",
        "capabilities": ["classification", "repair"],
        "adapter": "manysstubs4j",
        "import_hint": "Follow the mineSStuBs instructions and place sstubs JSON data under ml/data/raw/ManySStuBs4J",
    },
]

MODELS = [
    {
        "name": "codebert",
        "display_name": "CodeBERT",
        "provider_id": "microsoft/codebert-base",
        "task": "Five-class error classification",
        "fallback": "Static analysis remains available; no AI class is invented when the fine-tuned checkpoint is absent.",
    },
    {
        "name": "codet5",
        "display_name": "CodeT5",
        "provider_id": "Salesforce/codet5-small",
        "task": "Sequence-to-sequence automatic code repair",
        "fallback": "Only reviewed deterministic patches are offered; otherwise no corrected code is claimed.",
    },
    {
        # The API name stays "starcoder" for backward compatibility, but StarCoder2 is NOT
        # served: bigcode/starcoder2-3b needs ~6 GB and was OOM-killed on this 2 GB host
        # (measured: killed at 1.29 GB RSS). The served checkpoint is reported as-is, and every
        # explanation response carries a requirement_note saying the requirement was substituted.
        "name": "starcoder",
        "display_name": "Local code-explanation model (StarCoder2 requirement substituted)",
        "provider_id": "Qwen/Qwen2.5-Coder-0.5B-Instruct",
        "task": "Natural-language debugging explanations, grounded on the analyzer finding",
        "fallback": "Finding-specific rule-based explanations are explicitly labeled as fallback text.",
        "requirement_note": ("Original requirement named StarCoder2. Not implemented: the 3B "
                             "checkpoint does not fit this host, and smaller models are far too "
                             "slow (measured ~155-193 s per explanation on CPU)."),
    },
]

ERROR_TYPES = ["syntax", "runtime", "logic", "security", "no_error"]
SEVERITIES = ["low", "medium", "high", "critical"]
