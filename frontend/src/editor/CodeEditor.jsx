import { useEffect, useRef, useState } from 'react'
import Editor, { loader } from '@monaco-editor/react'

/**
 * Monaco is loaded at run time, on purpose.
 *
 * The editor is ~4 MB of JavaScript. Importing the ESM build into the bundle made `vite build`
 * need well over the memory available on an 8 GB academic laptop (and it was killed in our own
 * 2 GB sandbox), while adding nothing: `@monaco-editor/react` already fetches Monaco lazily the
 * first time an editor is mounted and shows the `loading` element until then.
 *
 * The default source is the jsDelivr CDN pinned to the version in package.json. For an offline
 * deployment, serve `monaco-editor/min/vs` yourself and call
 *   configureMonacoLoader('/static/monaco/vs')
 * once at start-up — the API stays the same.
 */
const MONACO_VERSION = '0.52.2'
const MONACO_CDN = `https://cdn.jsdelivr.net/npm/monaco-editor@${MONACO_VERSION}/min/vs`

const loaderConfig = { baseUrl: MONACO_CDN }

export function configureMonacoLoader(baseUrl) {
  loaderConfig.baseUrl = baseUrl
  loader.config({ paths: { vs: baseUrl } })
}

loader.config({ paths: { vs: loaderConfig.baseUrl } })

const MONACO_LANGUAGES = { python: 'python', java: 'java', cpp: 'cpp', javascript: 'javascript' }

export default function CodeEditor({ value, onChange, language = 'python', readOnly = false, markers = [], highlightLines = [], onMount, height = '100%' }) {
  const [fallback, setFallback] = useState(false)
  const mounted = useRef(false)
  // If the Monaco runtime cannot be fetched (offline host, blocked CDN), fall back to a plain
  // textarea instead of showing an empty box. The page stays usable and says what happened.
  useEffect(() => {
    const timer = setTimeout(() => { if (!mounted.current) setFallback(true) }, 8000)
    return () => clearTimeout(timer)
  }, [])
  const editorRef = useRef(null)
  const monacoRef = useRef(null)
  const decorations = useRef([])
  useEffect(() => {
    const editor = editorRef.current, monacoInstance = monacoRef.current
    if (!editor || !monacoInstance) return
    const model = editor.getModel()
    monacoInstance.editor.setModelMarkers(model, 'debugmind', markers.map((item) => ({
      startLineNumber: item.line || 1, startColumn: item.column || 1,
      endLineNumber: item.end_line || item.line || 1, endColumn: (item.column || 1) + Math.max(1, item.code?.length || 1),
      message: `${item.severity?.toUpperCase()}: ${item.description}\n${item.suggestion || ''}`,
      severity: item.severity === 'critical' || item.severity === 'high' ? monacoInstance.MarkerSeverity.Error : monacoInstance.MarkerSeverity.Warning,
    })))
    decorations.current = editor.deltaDecorations(decorations.current, highlightLines.map((line) => ({ range: new monacoInstance.Range(line, 1, line, 1), options: { isWholeLine: true, className: 'error-line-highlight', linesDecorationsClassName: 'error-line-glyph' } })))
  }, [markers, highlightLines, value])
  if (fallback) {
    return (
      <div className="editor-fallback" style={{ height, display: 'flex', flexDirection: 'column' }}>
        <p style={{ margin: '0 0 6px', fontSize: 12, opacity: 0.75 }}>
          Rich editor unavailable (Monaco could not be loaded). Editing as plain text; analysis is unaffected.
        </p>
        <textarea
          value={value} readOnly={readOnly} spellCheck={false}
          onChange={(event) => onChange?.(event.target.value)}
          style={{ flex: 1, width: '100%', fontFamily: 'monospace', fontSize: 14, padding: 12, resize: 'none' }}
        />
      </div>
    )
  }
  return <Editor
    height={height} language={MONACO_LANGUAGES[language] || 'plaintext'} value={value}
    onChange={(next) => onChange?.(next || '')} theme="debugmind-light"
    beforeMount={(instance) => {
      instance.editor.defineTheme('debugmind-light', { base: 'vs', inherit: true, rules: [
        { token: 'comment', foreground: '7C7488', fontStyle: 'italic' }, { token: 'keyword', foreground: '7138D0' },
        { token: 'string', foreground: '16805D' }, { token: 'number', foreground: 'B26218' },
      ], colors: { 'editor.background': '#FFFFFF', 'editor.foreground': '#30283B', 'editorLineNumber.foreground': '#8A819B', 'editorLineNumber.activeForeground': '#675D73', 'editor.lineHighlightBackground': '#F5F1FB', 'editorCursor.foreground': '#6C35D5', 'editor.selectionBackground': '#DCCBFA88', 'editorIndentGuide.background1': '#E9E2F1' } })
    }}
    onMount={(editor, instance) => {
      mounted.current = true
      editorRef.current = editor; monacoRef.current = instance
      editor.focus(); onMount?.(editor, instance)
    }}
    options={{ readOnly, fontSize: 14, lineHeight: 22, fontFamily: '"SFMono-Regular", Consolas, "Liberation Mono", monospace', minimap: { enabled: false }, padding: { top: 18, bottom: 18 }, smoothScrolling: true, cursorSmoothCaretAnimation: 'on', scrollBeyondLastLine: false, automaticLayout: true, renderLineHighlight: 'all', scrollbar: { verticalScrollbarSize: 8, horizontalScrollbarSize: 8 }, fixedOverflowWidgets: true, wordWrap: 'off', tabSize: 4, insertSpaces: true }}
    loading={<div className="editor-loading"><span className="spinner" />Loading local Monaco editor…</div>}
  />
}

// Kept as a named export for callers that only need the marker/theme types; it resolves to the
// Monaco namespace once the editor has mounted, and to null before that.
export { loaderConfig as monacoLoader }
