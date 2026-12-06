// Exercises the extension's real client code against the running backend.
// vscode is stubbed only for the configuration lookup; the HTTP path is untouched.
const Module = require('module');
const path = require('path');

const stub = {
  workspace: {
    getConfiguration: () => ({
      get: (key) => ({
        apiUrl: 'http://127.0.0.1:8000',
        apiToken: '',
        timeoutMs: 45000,
        includeAi: true,
      })[key],
    }),
  },
};
const origResolve = Module._resolveFilename;
Module._resolveFilename = function (request, ...rest) {
  if (request === 'vscode') return 'vscode-stub';
  return origResolve.call(this, request, ...rest);
};
require.cache['vscode-stub'] = { id: 'vscode-stub', filename: 'vscode-stub', loaded: true, exports: stub };

(async () => {
  const { analyze, backendLanguage, requestJson, DebugMindError } = require(path.join(__dirname, 'out/client.js'));

  let pass = 0, fail = 0;
  const check = (name, cond, detail = '') => {
    if (cond) { pass++; console.log(`  PASS  ${name}`); }
    else { fail++; console.log(`  FAIL  ${name} ${detail}`); }
  };

  // 1. language mapping
  check('python mapped', backendLanguage('python', 'a.py') === 'python');
  check('java mapped', backendLanguage('java', 'A.java') === 'java');
  check('cpp mapped (hpp)', backendLanguage('cpp', 'a.hpp') === 'cpp');
  check('c mapped', backendLanguage('c', 'a.c') === 'cpp');
  check('markdown rejected', backendLanguage('markdown', 'a.md') === null);

  // 2. real analyze call: buggy Python
  const py = 'def mean(nums):\n    return sum(nums) / len(nums)\n';
  const r1 = await analyze(py, 'python', 'mean.py');
  check('analyze returns findings', Array.isArray(r1.findings) && r1.findings.length > 0,
    JSON.stringify(r1.findings?.length));
  const f = r1.findings[0];
  check('finding has severity + category + line', !!(f.severity && f.category && f.line),
    JSON.stringify({ s: f.severity, c: f.category, l: f.line }));
  check('finding has plain explanation', !!f.explanation?.in_plain_words);
  console.log(`        -> ${f.severity} ${f.category} line ${f.line}: ${f.description}`);
  check('patch offered for this defect', r1.findings.some((x) => x.corrected_code),
    'no corrected_code on any finding');

  // 3. Java
  const java = 'public class T {\n  public static int avg(java.util.List<Integer> v) {\n    int s = 0;\n    for (int x : v) s += x;\n    return s / v.size();\n  }\n}\n';
  const r2 = await analyze(java, 'java', 'T.java');
  check('java findings', r2.findings.length > 0, String(r2.findings.length));
  console.log(`        -> ${r2.findings.map((x) => x.description.slice(0, 40)).join(' | ')}`);

  // 4. C++
  const cpp = '#include <cstdio>\n#include <string>\nvoid p(const std::string &t) {\n  printf("%s\\n", t);\n}\n';
  const r3 = await analyze(cpp, 'cpp', 'p.cpp');
  check('cpp findings', r3.findings.length > 0, String(r3.findings.length));

  // 5. clean code must stay silent
  const clean = 'def add(a, b):\n    return a + b\n';
  const r4 = await analyze(clean, 'python', 'clean.py');
  check('clean code -> 0 findings', r4.findings.length === 0, JSON.stringify(r4.findings.map((x) => x.description)));

  // 6. connection error handling
  try {
    await requestJson('GET', 'http://127.0.0.1:59999/api/health', '', 3000);
    check('refused connection raises', false);
  } catch (e) {
    check('refused connection raises actionable error', e instanceof DebugMindError && e.kind === 'unreachable',
      `${e.kind}: ${e.message}`);
    console.log(`        -> ${e.message}\n        -> hint: ${e.hint}`);
  }

  // 7. wrong URL (points at a static host) -> bad-response, not a crash
  try {
    await requestJson('GET', 'http://127.0.0.1:8000/nonexistent-path-xyz', '', 5000);
    check('404 path handled', true);
  } catch (e) {
    check('404 path handled', e instanceof DebugMindError, String(e));
  }

  // 8. invalid URL
  try {
    await requestJson('GET', 'not-a-url', '', 1000);
    check('invalid url raises config error', false);
  } catch (e) {
    check('invalid url raises config error', e instanceof DebugMindError && e.kind === 'config');
  }

  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail === 0 ? 0 : 1);
})().catch((e) => { console.error('SMOKE FAILED:', e); process.exit(1); });
