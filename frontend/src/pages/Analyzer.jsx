import { useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Braces, Check, Copy, Download, FileCode2, LoaderCircle, Play, RotateCcw, ShieldCheck, UploadCloud } from 'lucide-react'
// Paused runtime card icons: Bot, Info
import CodeEditor from '../editor/CodeEditor'
import { api, downloadText } from '../services/api'
import { Badge, PageHeader } from '../components/UI'
import { useToast } from '../components/Toast'

const sampleLibrary = {
  python: [
    { label: 'Runtime + security essentials', filename: 'runtime_security.py', code: `def average(nums):\n    return sum(nums) / len(nums)\n\ndef describe(value):\n    return "Value: " + value\n\npassword = "hardcoded-demo-secret"\nprint(average([]))\n` },
    { label: 'Logic and boundary review', filename: 'logic_review.py', code: `def check(values, expected):\n    if expected is 1:\n        return True\n    for index in range(len(values) + 1):\n        print(values[index])\n` },
    { label: 'Security-sensitive operations', filename: 'security_review.py', code: `import pickle\nimport subprocess\n\ndef inspect(payload, command):\n    value = eval(payload)\n    subprocess.run(command, shell=True)\n    return pickle.loads(payload)\n` },
  ],
  java: [
    { label: 'Null safety and array bounds', filename: 'UserDirectory.java', code: `public class UserDirectory {\n    public static void main(String[] args) {\n        String username = null;\n        System.out.println(username.length());\n\n        int[] scores = new int[3];\n        scores[3] = 100;\n    }\n}\n` },
    { label: 'SQL safety and loop boundaries', filename: 'AccountSearch.java', code: `import java.sql.Statement;\n\npublic class AccountSearch {\n    public void search(Statement statement, String username, int[] scores) throws Exception {\n        statement.executeQuery("SELECT * FROM users WHERE name = '" + username + "'");\n        for (int i = 0; i <= scores.length; i++) {\n            System.out.println(scores[i]);\n        }\n    }\n}\n` },
  ],
  cpp: [
    { label: 'Memory and input safety', filename: 'memory_safety.cpp', code: `#include <cstdio>\n\nvoid read_input() {\n    char buffer[16];\n    gets(buffer);\n    buffer[20] = 'x';\n}\n\nint main() {\n    read_input();\n    return 0;\n}\n` },
    { label: 'Bounds, ownership, and conditionals', filename: 'ownership_review.cpp', code: `int main() {\n    int values[3] = {1, 2, 3};\n    values[3] = 99;\n    int* score = new int(10);\n    int state = 0;\n    if (state = 1) {\n        return values[1];\n    }\n    return 0;\n}\n` },
  ],
  javascript: [
    { label: 'DOM sink and dynamic execution', filename: 'render_profile.js', code: `function renderProfile(profile, container) {\n  const html = '<h2>' + profile.name + '</h2>'\n  container.innerHTML = html\n  const settings = eval('(' + profile.settings + ')')\n  document.cookie = 'user=' + profile.name\n  return settings\n}\n` },
    { label: 'Syntax recovery and coercion', filename: 'checkout.js', code: `function total(items) {\n  let sum = 0\n  for (let i = 0; i <= items.length; i++) {\n    sum += items[i].price\n  }\n  if (sum == null) { return 0 }\n  return sum\n}\n\nconst raw = ;\n` },
  ],
}
const samples = Object.fromEntries(Object.entries(sampleLibrary).map(([language, items]) => [language, items[0].code]))
const extensions = { python: 'py', java: 'java', cpp: 'cpp', javascript: 'js' }

export default function Analyzer() {
  const [code, setCode] = useState(samples.python), [language, setLanguage] = useState('python')
  const [filename, setFilename] = useState('untitled.py'), [includeAI, setIncludeAI] = useState(true)
  const [executeEvidence, setExecuteEvidence] = useState(false)
  const [sampleIndex, setSampleIndex] = useState(0), [cursor, setCursor] = useState({ lineNumber: 1, column: 1 })
  const [analyzing, setAnalyzing] = useState(false), [dragging, setDragging] = useState(false)
  const [uploading, setUploading] = useState(false), [formatting, setFormatting] = useState(false)
  // Paused health runtime polling: const [health, setHealth] = useState(null)
  const editorRef = useRef(null), fileRef = useRef(null), analyzeRef = useRef(null), navigate = useNavigate(), notify = useToast()
  // useEffect(() => { api.health().then(setHealth).catch(() => {}) }, [])
  const changeLanguage = (next) => { setLanguage(next); setSampleIndex(0); setCode(samples[next]); setFilename(sampleLibrary[next][0].filename) }
  const chooseSample = (index) => { setSampleIndex(index); if (index < 0) return; const sample = sampleLibrary[language][index]; setCode(sample.code); setFilename(sample.filename) }
  const upload = async (file) => {
    if (!file) return
    setUploading(true)
    try { const result = await api.upload(file, language); setSampleIndex(-1); setCode(result.code); setLanguage(result.language); setFilename(result.filename); notify(`${result.filename} loaded without execution`) }
    catch (err) { notify(err.message, 'error', 7000) } finally { setUploading(false); setDragging(false) }
  }
  const analyze = async () => {
    if (!code.trim()) return notify('Add source code before starting analysis', 'error')
    setAnalyzing(true)
    try { const result = await api.analyze({ code, language, filename, include_ai: includeAI, execute_evidence: executeEvidence }); notify(`Analysis complete: ${result.summary.total} finding${result.summary.total === 1 ? '' : 's'}`); navigate(`/analysis/${result.id}`) }
    catch (err) { notify(err.message, 'error', 8000) } finally { setAnalyzing(false) }
  }
  analyzeRef.current = analyze
  const format = async () => {
    setFormatting(true)
    try { const result = await api.format({ code, language }); setCode(result.code); notify(`Source formatted with ${result.formatter}`) }
    catch (err) { notify(err.message, 'error', 8000) } finally { setFormatting(false) }
  }
  const copy = async () => { await navigator.clipboard.writeText(code); notify('Source copied to clipboard') }
  return <>
    <PageHeader eyebrow="HYBRID ANALYSIS WORKBENCH" title="Code Analyzer" description="Inspect source with real parsers and linters. AI inference is used only when configured." actions={<div className="secure-label"><ShieldCheck /> {executeEvidence ? 'Isolated execution enabled for this run' : 'Static-only execution policy'}</div>} />
    <div className="analyzer-layout">
      <section className="card editor-card">
        <div className="editor-toolbar"><div className="editor-file"><FileCode2 /><input value={filename} onChange={(e) => setFilename(e.target.value)} aria-label="Filename" /><Badge tone="neutral">{language === 'cpp' ? 'C++' : language === 'javascript' ? 'JavaScript' : language}</Badge></div><div className="editor-actions"><button className="icon-text-btn" onClick={copy}><Copy /> Copy</button><button className="icon-text-btn" disabled={formatting} onClick={format}>{formatting ? <LoaderCircle className="spin" /> : <Braces />} Format</button><button className="icon-text-btn" onClick={() => downloadText(code, filename)}><Download /> Download</button></div></div>
        <div className="editor-wrap"><CodeEditor value={code} onChange={(value) => { setCode(value); setSampleIndex(-1) }} language={language} onMount={(editor, instance) => { editorRef.current = editor; editor.onDidChangeCursorPosition((event) => setCursor({ lineNumber: event.position.lineNumber, column: event.position.column })); editor.addCommand(instance.KeyMod.CtrlCmd | instance.KeyCode.Enter, () => analyzeRef.current?.()) }} /></div>
        <div className="editor-statusbar"><span>Ln {cursor.lineNumber}, Col {cursor.column}</span><span>{code.split('\n').length} lines · {code.length} chars</span><span>UTF-8 · Spaces: 4</span><span className="status-right"><i /> Monaco editor ready</span></div>
      </section>
      <aside className="analyzer-controls">
        <section className="card control-card"><div className="control-title"><span>Analysis setup</span><Badge tone="low" dot>Ready</Badge></div>
          <label className="field-label">Programming language</label><div className="language-selector">{['python', 'java', 'cpp', 'javascript'].map((item) => <button key={item} className={language === item ? 'selected' : ''} onClick={() => changeLanguage(item)}><span className={`language-dot lang-${item}`} />{item === 'cpp' ? 'C++' : item === 'javascript' ? 'JavaScript' : item[0].toUpperCase() + item.slice(1)}{language === item && <Check />}</button>)}</div>
          <div className="divider" /><label className="field-label" htmlFor="example-scenario">Example scenario</label><select id="example-scenario" className="sample-select" value={sampleIndex} onChange={(e) => chooseSample(Number(e.target.value))}><option value={-1}>Custom / edited source</option>{sampleLibrary[language].map((sample, index) => <option key={sample.label} value={index}>{sample.label}</option>)}</select><small className="sample-note">Curated source input · findings produced by real analyzers</small>
          <div className="divider" /><label className="field-label">Upload source file</label><div className={`dropzone ${dragging ? 'dragging' : ''}`} onDragOver={(e) => { e.preventDefault(); setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={(e) => { e.preventDefault(); upload(e.dataTransfer.files[0]) }} onClick={() => fileRef.current.click()}><input ref={fileRef} type="file" hidden accept=".py,.java,.cpp,.cc,.cxx,.h,.hpp,.js,.mjs,.cjs,.jsx" onChange={(e) => upload(e.target.files[0])} />{uploading ? <LoaderCircle className="spin" /> : <UploadCloud />}<strong>{dragging ? 'Drop to load source' : 'Drag & drop your file'}</strong><span>or <u>browse files</u></span><small>.py, .java, .cpp, .js · UTF-8 · max 1 MB</small></div>
          <label className="toggle-row"><div><strong>Include configured AI</strong><span>3-Language ML models when available</span></div><input type="checkbox" checked={includeAI} onChange={(e) => setIncludeAI(e.target.checked)} /><i /></label>
          {/* Paused host execution toggle (host execution disabled by security policy)
          <label className="toggle-row"><div><strong>Execution evidence (opt-in)</strong><span>Runs this snippet in a resource-limited worker to confirm runtime faults. Leave off for static-only analysis.</span></div><input type="checkbox" checked={executeEvidence} onChange={(e) => setExecuteEvidence(e.target.checked)} /><i /></label>
          */}
          <button className="btn btn-primary btn-lg analyze-btn" disabled={analyzing || !code.trim()} onClick={analyze}>{analyzing ? <><LoaderCircle className="spin" /> Running real analysis…</> : <><Play /> Analyze Code <span>⌘ ↵</span></>}</button>
          <button className="btn btn-ghost btn-block" onClick={() => { setCode(''); setSampleIndex(-1); notify('Editor cleared', 'info') }}><RotateCcw /> Clear & reset</button>
        </section>
        {/* Paused Runtime transparency card (kept for future full ML server tier)
        <section className="card runtime-card"><div className="runtime-heading"><Bot /><strong>Runtime transparency</strong></div><p>{health?.models?.enabled ? 'AI is enabled. Model states below are reported by the backend.' : 'AI is currently disabled. You will receive genuine static findings and labeled fallback explanations.'}</p><div className="runtime-models">{health?.models?.models && Object.entries(health.models.models).map(([name, status]) => <div key={name}><span>{name === 'starcoder' ? 'StarCoder2' : name === 'codet5' ? 'CodeT5' : name === 'security_twin' ? 'Security Twin' : name === 'security_3lang' ? '3-Lang Security' : (name === 'defect_3lang' || name === 'defect_tfidf') ? '3-Lang Classifier' : 'CodeBERT'}</span><Badge tone={status.state === 'configured_lazy' ? 'medium' : 'neutral'}>{status.state.replaceAll('_', ' ')}</Badge></div>)}</div><div className="runtime-note"><Info /> No accuracy or AI output is fabricated when a checkpoint is unavailable.</div></section>
        */}
      </aside>
    </div>
  </>
}
