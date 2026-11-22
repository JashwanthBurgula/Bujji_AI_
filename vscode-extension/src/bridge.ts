/**
 * bridge.ts — VS Code command handlers
 *
 * Called by extension.ts dispatch loop. Each function runs inside VS Code's
 * extension host and has full access to the vscode API.
 */

import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import * as cp from 'child_process';

// ─── Size caps ────────────────────────────────────────────────────────────────
const MAX_FILE_BYTES = 80 * 1024;       // 80 KB for active file
const MAX_IMPORT_BYTES = 20 * 1024;     // 20 KB per import
const MAX_IMPORTS = 3;

// ─── getActiveContext ─────────────────────────────────────────────────────────
export async function getActiveContext(): Promise<object> {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    return { error: 'no_active_editor' };
  }

  const doc = editor.document;
  const filePath = doc.uri.fsPath;
  const language = doc.languageId;
  let text = doc.getText();
  if (Buffer.byteLength(text, 'utf-8') > MAX_FILE_BYTES) {
    // Truncate at byte boundary, keeping full lines
    text = Buffer.from(text, 'utf-8').subarray(0, MAX_FILE_BYTES).toString('utf-8');
    const lastNL = text.lastIndexOf('\n');
    if (lastNL > 0) { text = text.substring(0, lastNL); }
    text += '\n// [Bujji: file truncated at 80 KB]\n';
  }

  // Selection
  const sel = editor.selection;
  const selection = sel.isEmpty ? '' : doc.getText(sel);

  // Cursor
  const cursor = { line: sel.active.line + 1, col: sel.active.character + 1 };

  // Diagnostics (errors and warnings only)
  const rawDiags = vscode.languages.getDiagnostics(doc.uri);
  const diagnostics = rawDiags
    .filter(d => d.severity <= vscode.DiagnosticSeverity.Warning)
    .map(d => ({
      line: d.range.start.line + 1,
      col: d.range.start.character + 1,
      severity: d.severity === vscode.DiagnosticSeverity.Error ? 'error' : 'warning',
      message: d.message,
      source: d.source ?? '',
    }));

  // Imported files (best-effort)
  const imports = await resolveImports(filePath, language);

  return { filePath, language, text, selection, cursor, diagnostics, imports };
}

async function resolveImports(
  filePath: string,
  language: string
): Promise<Array<{ path: string; text: string }>> {
  const dir = path.dirname(filePath);
  const result: Array<{ path: string; text: string }> = [];

  // Simple regex-based import extraction (covers Python, JS/TS)
  let source: string;
  try { source = fs.readFileSync(filePath, 'utf-8'); } catch { return result; }

  const patterns: RegExp[] = [];
  if (language === 'python') {
    patterns.push(
      /^from\s+([\w.]+)\s+import/gm,
      /^import\s+([\w.]+)/gm
    );
  } else if (['javascript', 'typescript', 'javascriptreact', 'typescriptreact'].includes(language)) {
    patterns.push(/(?:import|require)\s*[\s(]["']([^"']+)["']/g);
  }

  const seen = new Set<string>();
  for (const pat of patterns) {
    let m: RegExpExecArray | null;
    pat.lastIndex = 0;
    while ((m = pat.exec(source)) !== null && result.length < MAX_IMPORTS) {
      const rawMod = m[1];
      // Convert module.path to relative file candidate
      const rel = rawMod.replace(/\./g, path.sep) + '.py';
      const candidates = [
        path.join(dir, rel),
        path.join(dir, rawMod),
        path.join(dir, rawMod + '.py'),
        path.join(dir, rawMod + '.ts'),
        path.join(dir, rawMod + '.js'),
      ];
      for (const c of candidates) {
        if (seen.has(c) || !fs.existsSync(c)) { continue; }
        seen.add(c);
        try {
          let txt = fs.readFileSync(c, 'utf-8');
          if (Buffer.byteLength(txt, 'utf-8') > MAX_IMPORT_BYTES) {
            txt = Buffer.from(txt, 'utf-8').subarray(0, MAX_IMPORT_BYTES).toString('utf-8');
            txt += '\n// [truncated]\n';
          }
          result.push({ path: c, text: txt });
        } catch { /* skip unreadable */ }
        break;
      }
    }
  }
  return result;
}

// ─── openFile ─────────────────────────────────────────────────────────────────
export async function openFile(filePath: string, line?: number): Promise<object> {
  try {
    const uri = vscode.Uri.file(filePath);
    const doc = await vscode.workspace.openTextDocument(uri);
    
    // Always open in the existing column or ViewColumn.One to prevent split-editor duplicates
    const existingEditor = vscode.window.visibleTextEditors.find(
      e => e.document.uri.fsPath.toLowerCase() === doc.uri.fsPath.toLowerCase()
    );
    const targetColumn = existingEditor?.viewColumn ?? vscode.ViewColumn.One;

    const options: vscode.TextDocumentShowOptions = {
      viewColumn: targetColumn,
      preview: false,
      preserveFocus: false
    };
    if (line !== undefined && line > 0) {
      const pos = new vscode.Position(line - 1, 0);
      options.selection = new vscode.Range(pos, pos);
    }
    await vscode.window.showTextDocument(doc, options);
    return { ok: true };
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    return { error: msg };
  }
}

// ─── applyEdit ────────────────────────────────────────────────────────────────
export interface EditRange {
  startLine: number;  // 1-based
  startCol: number;
  endLine: number;
  endCol: number;
}

export async function applyEdit(
  edits: Array<{ range: EditRange; newText: string }>,
  filePath?: string
): Promise<object> {
  let doc: vscode.TextDocument | undefined;

  // 1. If filePath is specified, open that exact file
  if (filePath) {
    try {
      doc = await vscode.workspace.openTextDocument(vscode.Uri.file(filePath));
    } catch (e) {
      console.warn('[BujjiCopilot] Could not open specified filePath:', filePath, e);
      return { error: `Could not open file: ${filePath}` };
    }
  }

  // 2. Otherwise fall back ONLY to the currently active text editor
  if (!doc) {
    doc = vscode.window.activeTextEditor?.document;
  }

  if (!doc) {
    return { error: 'no_active_editor' };
  }

  // Find if this document is already visible in any editor column (never create duplicate tabs)
  const existingEditor = vscode.window.visibleTextEditors.find(
    e => e.document.uri.fsPath.toLowerCase() === doc!.uri.fsPath.toLowerCase()
  );
  const targetColumn = existingEditor?.viewColumn ?? vscode.ViewColumn.One;

  const targetEditor = await vscode.window.showTextDocument(doc, {
    viewColumn: targetColumn,
    preview: false,
    preserveFocus: false
  });

  const wsEdit = new vscode.WorkspaceEdit();

  for (const e of edits) {
    const r = e.range;
    const startLineIdx = Math.max(0, r.startLine - 1);
    const startColIdx = Math.max(0, r.startCol - 1);
    const endLineIdx = Math.min(Math.max(0, r.endLine - 1), doc.lineCount - 1);
    const lineLen = doc.lineAt(endLineIdx).text.length;
    const endColIdx = r.endCol >= 900 ? lineLen : Math.min(Math.max(0, r.endCol - 1), lineLen);

    const vsRange = new vscode.Range(
      new vscode.Position(startLineIdx, startColIdx),
      new vscode.Position(endLineIdx, endColIdx)
    );
    wsEdit.replace(doc.uri, vsRange, e.newText);
  }

  const ok = await vscode.workspace.applyEdit(wsEdit);
  if (ok) {
    try {
      await doc.save();
      // Scroll editor to line 1 so user immediately sees the clean, updated code in place
      targetEditor.revealRange(new vscode.Range(0, 0, 0, 0), vscode.TextEditorRevealType.AtTop);
    } catch (saveErr) {
      console.warn('[BujjiCopilot] Could not auto-save after applyEdit:', saveErr);
    }
  }
  return { ok, totalEdits: edits.length };
}

// ─── runTask ──────────────────────────────────────────────────────────────────
export async function runTask(command: string, cwd?: string): Promise<object> {
  return new Promise((resolve) => {
    const workingDir = cwd ?? vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ?? process.cwd();
    cp.exec(command, { cwd: workingDir, timeout: 60_000 }, (err, stdout, stderr) => {
      resolve({
        exitCode: err?.code ?? 0,
        stdout: stdout.substring(0, 8000),
        stderr: stderr.substring(0, 4000),
        ok: !err || err.code === 0,
      });
    });
  });
}
