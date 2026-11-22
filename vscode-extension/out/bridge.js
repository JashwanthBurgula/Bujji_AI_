"use strict";
/**
 * bridge.ts — VS Code command handlers
 *
 * Called by extension.ts dispatch loop. Each function runs inside VS Code's
 * extension host and has full access to the vscode API.
 */
var __createBinding = (this && this.__createBinding) || (Object.create ? (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    var desc = Object.getOwnPropertyDescriptor(m, k);
    if (!desc || ("get" in desc ? !m.__esModule : desc.writable || desc.configurable)) {
      desc = { enumerable: true, get: function() { return m[k]; } };
    }
    Object.defineProperty(o, k2, desc);
}) : (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    o[k2] = m[k];
}));
var __setModuleDefault = (this && this.__setModuleDefault) || (Object.create ? (function(o, v) {
    Object.defineProperty(o, "default", { enumerable: true, value: v });
}) : function(o, v) {
    o["default"] = v;
});
var __importStar = (this && this.__importStar) || (function () {
    var ownKeys = function(o) {
        ownKeys = Object.getOwnPropertyNames || function (o) {
            var ar = [];
            for (var k in o) if (Object.prototype.hasOwnProperty.call(o, k)) ar[ar.length] = k;
            return ar;
        };
        return ownKeys(o);
    };
    return function (mod) {
        if (mod && mod.__esModule) return mod;
        var result = {};
        if (mod != null) for (var k = ownKeys(mod), i = 0; i < k.length; i++) if (k[i] !== "default") __createBinding(result, mod, k[i]);
        __setModuleDefault(result, mod);
        return result;
    };
})();
Object.defineProperty(exports, "__esModule", { value: true });
exports.getActiveContext = getActiveContext;
exports.openFile = openFile;
exports.applyEdit = applyEdit;
exports.runTask = runTask;
const vscode = __importStar(require("vscode"));
const fs = __importStar(require("fs"));
const path = __importStar(require("path"));
const cp = __importStar(require("child_process"));
// ─── Size caps ────────────────────────────────────────────────────────────────
const MAX_FILE_BYTES = 80 * 1024; // 80 KB for active file
const MAX_IMPORT_BYTES = 20 * 1024; // 20 KB per import
const MAX_IMPORTS = 3;
// ─── getActiveContext ─────────────────────────────────────────────────────────
async function getActiveContext() {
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
        if (lastNL > 0) {
            text = text.substring(0, lastNL);
        }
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
async function resolveImports(filePath, language) {
    const dir = path.dirname(filePath);
    const result = [];
    // Simple regex-based import extraction (covers Python, JS/TS)
    let source;
    try {
        source = fs.readFileSync(filePath, 'utf-8');
    }
    catch {
        return result;
    }
    const patterns = [];
    if (language === 'python') {
        patterns.push(/^from\s+([\w.]+)\s+import/gm, /^import\s+([\w.]+)/gm);
    }
    else if (['javascript', 'typescript', 'javascriptreact', 'typescriptreact'].includes(language)) {
        patterns.push(/(?:import|require)\s*[\s(]["']([^"']+)["']/g);
    }
    const seen = new Set();
    for (const pat of patterns) {
        let m;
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
                if (seen.has(c) || !fs.existsSync(c)) {
                    continue;
                }
                seen.add(c);
                try {
                    let txt = fs.readFileSync(c, 'utf-8');
                    if (Buffer.byteLength(txt, 'utf-8') > MAX_IMPORT_BYTES) {
                        txt = Buffer.from(txt, 'utf-8').subarray(0, MAX_IMPORT_BYTES).toString('utf-8');
                        txt += '\n// [truncated]\n';
                    }
                    result.push({ path: c, text: txt });
                }
                catch { /* skip unreadable */ }
                break;
            }
        }
    }
    return result;
}
// ─── openFile ─────────────────────────────────────────────────────────────────
async function openFile(filePath, line) {
    try {
        const uri = vscode.Uri.file(filePath);
        const doc = await vscode.workspace.openTextDocument(uri);
        const options = {};
        if (line !== undefined && line > 0) {
            const pos = new vscode.Position(line - 1, 0);
            options.selection = new vscode.Range(pos, pos);
        }
        await vscode.window.showTextDocument(doc, options);
        return { ok: true };
    }
    catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        return { error: msg };
    }
}
async function applyEdit(edits) {
    const editor = vscode.window.activeTextEditor;
    if (!editor) {
        return { error: 'no_active_editor' };
    }
    const wsEdit = new vscode.WorkspaceEdit();
    for (const e of edits) {
        const r = e.range;
        const vsRange = new vscode.Range(new vscode.Position(r.startLine - 1, r.startCol - 1), new vscode.Position(r.endLine - 1, r.endCol - 1));
        wsEdit.replace(editor.document.uri, vsRange, e.newText);
    }
    const ok = await vscode.workspace.applyEdit(wsEdit);
    return { ok, totalEdits: edits.length };
}
// ─── runTask ──────────────────────────────────────────────────────────────────
async function runTask(command, cwd) {
    return new Promise((resolve) => {
        const workingDir = cwd ?? vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ?? process.cwd();
        cp.exec(command, { cwd: workingDir, timeout: 60000 }, (err, stdout, stderr) => {
            resolve({
                exitCode: err?.code ?? 0,
                stdout: stdout.substring(0, 8000),
                stderr: stderr.substring(0, 4000),
                ok: !err || err.code === 0,
            });
        });
    });
}
//# sourceMappingURL=bridge.js.map