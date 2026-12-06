import * as vscode from 'vscode';
import { Finding, backendLanguage, analyze, DebugMindError, summariseTools } from './client';

const SEVERITY_MAP: Record<string, vscode.DiagnosticSeverity> = {
  critical: vscode.DiagnosticSeverity.Error,
  high: vscode.DiagnosticSeverity.Error,
  medium: vscode.DiagnosticSeverity.Warning,
  low: vscode.DiagnosticSeverity.Information,
};

let diagnosticCollection: vscode.DiagnosticCollection;
let output: vscode.OutputChannel;
/** Findings of the most recent analysis, keyed by file, so apply-fix knows the payload. */
const lastFindings = new Map<string, Finding[]>();

export function activate(context: vscode.ExtensionContext) {
  diagnosticCollection = vscode.languages.createDiagnosticCollection('debugmind');
  context.subscriptions.push(diagnosticCollection);

  output = vscode.window.createOutputChannel('DebugMind AI');
  context.subscriptions.push(output);

  context.subscriptions.push(
    vscode.commands.registerCommand('debugmind.analyzeFile', () => analyzeActiveFile()),
    vscode.commands.registerCommand('debugmind.applyFix', () => previewAndApplyFix()),
    vscode.commands.registerCommand('debugmind.clearDiagnostics', () => {
      diagnosticCollection.clear();
      lastFindings.clear();
      void vscode.window.showInformationMessage('DebugMind: diagnostics cleared.');
    }),
    vscode.commands.registerCommand('debugmind.checkConnection', () => checkConnection())
  );

  // Re-analyzing on save is opt-in: an accidental request per keystroke is not free.
  context.subscriptions.push(
    vscode.workspace.onDidSaveTextDocument((document) => {
      if (vscode.workspace.getConfiguration('debugmind').get<boolean>('analyzeOnSave') === true) {
        void analyzeDocument(document, { quiet: true });
      }
    })
  );
}

export function deactivate() {
  diagnosticCollection?.dispose();
}

function activeDocument(): vscode.TextDocument | undefined {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    void vscode.window.showWarningMessage('DebugMind: open a source file first.');
    return undefined;
  }
  return editor.document;
}

async function analyzeActiveFile(): Promise<void> {
  const document = activeDocument();
  if (document) { await analyzeDocument(document, { quiet: false }); }
}

async function analyzeDocument(
  document: vscode.TextDocument,
  options: { quiet: boolean }
): Promise<void> {
  const language = backendLanguage(document.languageId, document.fileName);
  if (!language) {
    void vscode.window.showWarningMessage(
      'DebugMind supports Python, Java and C++ files. This file is ' +
      `"${document.languageId}".`);
    return;
  }

  const fileName = document.fileName.split(/[\\/]/).pop() || 'untitled';
  const source = document.getText();
  if (!source.trim()) {
    void vscode.window.showInformationMessage('DebugMind: the file is empty.');
    return;
  }

  await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: `DebugMind is analyzing ${fileName}…`, cancellable: false },
    async () => {
      try {
        const started = Date.now();
        const response = await analyze(source, language, fileName);
        const elapsed = Date.now() - started;

        diagnosticCollection.set(document.uri, toDiagnostics(response.findings, document));
        lastFindings.set(document.uri.toString(), response.findings);

        logAnalysis(fileName, response, elapsed, source);
        if (!options.quiet) { reportResult(fileName, response, elapsed); }
      } catch (error) {
        lastFindings.delete(document.uri.toString());
        diagnosticCollection.delete(document.uri);
        presentError(error);
      }
    }
  );
}

function toDiagnostics(findings: Finding[], document: vscode.TextDocument): vscode.Diagnostic[] {
  return findings.map((finding) => {
    const lineIndex = Math.max(0, Math.min(finding.line - 1, Math.max(0, document.lineCount - 1)));
    const lineText = document.lineAt(lineIndex).text;
    const startColumn = Math.max(0, (finding.column ?? 1) - 1);
    const endColumn = Math.max(startColumn + 1, lineText.length);
    const range = new vscode.Range(lineIndex, startColumn, lineIndex, endColumn);

    const severity = SEVERITY_MAP[finding.severity?.toLowerCase()] ?? vscode.DiagnosticSeverity.Warning;
    const diagnostic = new vscode.Diagnostic(
      range,
      finding.description,
      severity
    );
    diagnostic.source = `DebugMind (${finding.category})`;
    diagnostic.code = finding.fingerprint ?? finding.category;

    const plain = finding.explanation?.in_plain_words;
    const related: vscode.DiagnosticRelatedInformation[] = [];
    const detail = [
      plain ? `In plain words: ${plain}` : '',
      finding.reason ? `Why: ${finding.reason}` : '',
      finding.suggestion ? `Suggested fix: ${finding.suggestion}` : '',
      finding.corrected_code ? 'A verified patch is available — run "DebugMind: Preview and Apply Fix at Cursor".' : '',
    ].filter(Boolean).join('\n\n');
    if (detail) {
      related.push(new vscode.DiagnosticRelatedInformation(
        new vscode.Location(document.uri, range), detail));
    }
    diagnostic.relatedInformation = related;
    return diagnostic;
  });
}

function reportResult(fileName: string, response: { findings: Finding[] }, elapsed: number): void {
  const count = response.findings.length;
  const tools = summariseTools(response as never);
  if (count === 0) {
    void vscode.window.showInformationMessage(`DebugMind: no issues in ${fileName} (${elapsed} ms, ${tools}).`);
    return;
  }
  const counts = response.findings.reduce<Record<string, number>>((acc, finding) => {
    const key = finding.severity?.toLowerCase() || 'unknown';
    acc[key] = (acc[key] ?? 0) + 1;
    return acc;
  }, {});
  const breakdown = Object.entries(counts).map(([severity, n]) => `${n} ${severity}`).join(', ');
  void vscode.window.showWarningMessage(
    `DebugMind found ${count} issue${count === 1 ? '' : 's'} in ${fileName}: ${breakdown}.`);
}

function logAnalysis(fileName: string, response: { findings: Finding[]; language?: string; model_status?: unknown },
                    elapsed: number, source: string): void {
  output.appendLine('');
  output.appendLine('─'.repeat(72));
  output.appendLine(`Analyzed ${fileName} — ${response.language ?? 'auto'} — ${source.split('\n').length} lines — ${elapsed} ms`);
  const modelStatus = JSON.stringify(response.model_status ?? {});
  output.appendLine(`model_status: ${modelStatus.slice(0, 300)}`);
  for (const finding of response.findings) {
    output.appendLine(
      `  [${finding.severity.toUpperCase()}] ${finding.category} line ${finding.line}: ${finding.description}`);
    if (finding.explanation?.why_it_is_wrong) { output.appendLine(`      why: ${finding.explanation.why_it_is_wrong}`); }
    if (finding.corrected_code) { output.appendLine('      patch: available'); }
  }
}

function presentError(error: unknown): void {
  if (error instanceof DebugMindError) {
    output.appendLine(`ERROR (${error.kind}): ${error.message}`);
    output.appendLine(`HINT: ${error.hint}`);
    void vscode.window.showErrorMessage(`DebugMind: ${error.message}`, 'Show Details').then((choice) => {
      if (choice === 'Show Details') { output.show(true); }
    });
    return;
  }
  const message = error instanceof Error ? error.message : String(error);
  output.appendLine(`ERROR: ${message}`);
  void vscode.window.showErrorMessage(`DebugMind: ${message}`);
}

async function checkConnection(): Promise<void> {
  const config = vscode.workspace.getConfiguration('debugmind');
  const apiUrl = (config.get<string>('apiUrl') || '').replace(/\/+$/, '');
  const token = config.get<string>('apiToken') || '';
  const timeoutMs = config.get<number>('timeoutMs') || 45000;

  await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: 'DebugMind: checking the API connection…', cancellable: false },
    async () => {
      try {
        const { requestJson } = await import('./client');
        const result = await requestJson('GET', `${apiUrl}/api/health`, token, timeoutMs);
        if (result.status !== 200) {
          throw new DebugMindError(`Health check returned HTTP ${result.status}.`,
            'The URL is reachable but this endpoint did not answer successfully.', 'bad-response');
        }
        const health = JSON.parse(result.body) as Record<string, unknown>;
        const models = health.models as Record<string, unknown> | undefined;
        output.appendLine(`health: ${result.body.slice(0, 400)}`);
        void vscode.window.showInformationMessage(
          `DebugMind API reachable. database=${health.database ?? '?'}, models.enabled=${models?.enabled ?? '?'}`);
      } catch (error) {
        presentError(error);
      }
    }
  );
}

/**
 * Show the patch in a diff-style preview and apply it only after explicit confirmation.
 * Nothing is written to the file before the user presses Apply.
 */
async function previewAndApplyFix(): Promise<void> {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    void vscode.window.showWarningMessage('DebugMind: open a source file first.');
    return;
  }
  const document = editor.document;
  const findings = lastFindings.get(document.uri.toString());
  if (!findings || findings.length === 0) {
    void vscode.window.showInformationMessage(
      'DebugMind: run "DebugMind: Analyze Current File" first — no findings are cached for this file.');
    return;
  }

  const cursorLine = editor.selection.active.line + 1;
  const patched = findings.filter((finding) => Boolean(finding.corrected_code));
  if (patched.length === 0) {
    void vscode.window.showWarningMessage(
      'DebugMind: no verified patch is available for this file. The fix engine only offers a patch when the patched source still parses or compiles.');
    return;
  }

  // Prefer the finding on the cursor line, then the closest one.
  const ordered = [...patched].sort(
    (a, b) => Math.abs(a.line - cursorLine) - Math.abs(b.line - cursorLine));
  const picked = await vscode.window.showQuickPick(
    ordered.map((finding) => ({
      label: `Line ${finding.line}: ${finding.description}`,
      description: `${finding.severity} · ${finding.category}`,
      finding,
    })),
    { placeHolder: 'Which finding do you want to fix?' }
  );
  if (!picked) { return; }

  const finding = picked.finding;
  const patchedText = finding.corrected_code as string;

  // Show the patch as a read-only diff: original on the left, patch on the right.
  const original = await vscode.workspace.openTextDocument({
    content: document.getText(), language: document.languageId });
  const proposal = await vscode.workspace.openTextDocument({
    content: patchedText, language: document.languageId });
  await vscode.commands.executeCommand(
    'vscode.diff',
    original.uri,
    proposal.uri,
    `DebugMind patch preview — line ${finding.line} (${finding.severity})`
  );

  const confirmation = await vscode.window.showWarningMessage(
    `Apply the patch for line ${finding.line}? It replaces the whole file and was verified by the backend ` +
    `(${String((finding.metadata as Record<string, unknown> | null)?.['patch_verification'] ?? 'not verified')}).`,
    { modal: true },
    'Apply', 'Reject'
  );

  if (confirmation !== 'Apply') {
    output.appendLine(`patch rejected by user: line ${finding.line}`);
    void vscode.window.showInformationMessage('DebugMind: patch rejected, the file is unchanged.');
    return;
  }

  const fullRange = new vscode.Range(
    document.positionAt(0), document.positionAt(document.getText().length));
  const edit = new vscode.WorkspaceEdit();
  edit.replace(document.uri, fullRange, patchedText);
  const applied = await vscode.workspace.applyEdit(edit);
  if (applied) {
    output.appendLine(`patch applied: line ${finding.line}`);
    void vscode.window.showInformationMessage('DebugMind: patch applied. Re-run the analysis to confirm.');
  } else {
    void vscode.window.showErrorMessage('DebugMind: VS Code refused the edit. The file may be read-only.');
  }
}
