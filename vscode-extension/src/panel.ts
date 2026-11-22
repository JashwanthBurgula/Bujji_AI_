/**
 * panel.ts — Analysis Results WebView Panel
 *
 * Displays structured Bujji code analysis output in a VS Code side panel.
 * Re-uses the same panel instance across multiple analyses.
 */

import * as vscode from 'vscode';

export class AnalysisPanel {
  private static currentPanel: AnalysisPanel | undefined;
  private readonly _panel: vscode.WebviewPanel;
  private _analysisData: object | null = null;

  public static show(extensionUri: vscode.Uri): void {
    if (AnalysisPanel.currentPanel) {
      AnalysisPanel.currentPanel._panel.reveal(vscode.ViewColumn.Beside, true);
      return;
    }
    const panel = vscode.window.createWebviewPanel(
      'bujjiAnalysis',
      'Bujji: Code Analysis',
      { viewColumn: vscode.ViewColumn.Beside, preserveFocus: true },
      { enableScripts: true, retainContextWhenHidden: true }
    );
    AnalysisPanel.currentPanel = new AnalysisPanel(panel);
  }

  public static update(analysis: object): void {
    if (!AnalysisPanel.currentPanel) { return; }
    AnalysisPanel.currentPanel._analysisData = analysis;
    AnalysisPanel.currentPanel._refresh();
  }

  private constructor(panel: vscode.WebviewPanel) {
    this._panel = panel;
    this._panel.onDidDispose(() => { AnalysisPanel.currentPanel = undefined; });
    this._refresh();
  }

  private _refresh(): void {
    this._panel.webview.html = this._buildHtml(this._analysisData);
  }

  private _buildHtml(data: object | null): string {
    const json = data ? JSON.stringify(data, null, 2) : null;
    const content = data ? this._renderAnalysis(data as AnalysisResult) : '<p class="empty">Waiting for Bujji analysis...</p>';

    return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Bujji Code Analysis</title>
<style>
  body { font-family: var(--vscode-font-family); padding: 16px; color: var(--vscode-foreground); background: var(--vscode-editor-background); }
  h1 { font-size: 1.2em; margin-bottom: 12px; display: flex; align-items: center; gap: 8px; }
  h2 { font-size: 1em; margin: 16px 0 8px; border-bottom: 1px solid var(--vscode-panel-border); padding-bottom: 4px; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 12px; font-size: 0.75em; font-weight: bold; }
  .error   { background: #c00; color: #fff; }
  .warning { background: #e90; color: #000; }
  .info    { background: #06a; color: #fff; }
  .bug { border-left: 3px solid var(--vscode-editorError-foreground); padding: 8px 12px; margin-bottom: 8px; background: var(--vscode-inputValidation-errorBackground, #2a0000); border-radius: 4px; }
  .missing { border-left: 3px solid var(--vscode-editorWarning-foreground); padding: 8px 12px; margin-bottom: 8px; background: var(--vscode-inputValidation-warningBackground, #1a1000); border-radius: 4px; }
  .rating-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 8px; margin-top: 8px; }
  .rating-card { background: var(--vscode-input-background); border-radius: 6px; padding: 10px; text-align: center; }
  .rating-card .score { font-size: 1.6em; font-weight: bold; }
  .rating-card .label { font-size: 0.75em; opacity: 0.7; margin-top: 2px; }
  .overall .score { color: #4caf50; }
  .summary { background: var(--vscode-input-background); border-radius: 6px; padding: 12px; font-style: italic; margin-bottom: 12px; }
  .empty { opacity: 0.5; font-style: italic; }
  .line-no { opacity: 0.6; font-size: 0.85em; }
  .fix { margin-top: 4px; font-size: 0.9em; opacity: 0.85; }
  pre { background: var(--vscode-textBlockQuote-background); padding: 8px; border-radius: 4px; overflow-x: auto; font-size: 0.85em; margin-top: 8px; }
  details summary { cursor: pointer; opacity: 0.6; font-size: 0.85em; margin-top: 4px; }
</style>
</head>
<body>
<h1>🤖 Bujji Code Analysis</h1>
${content}
${json ? `<details><summary>Raw JSON</summary><pre>${json.replace(/</g,'&lt;')}</pre></details>` : ''}
</body>
</html>`;
  }

  private _renderAnalysis(a: AnalysisResult): string {
    const scoreColor = (s: number) => s >= 8 ? '#4caf50' : s >= 6 ? '#ff9800' : '#f44336';
    const parts: string[] = [];

    // Summary
    if (a.summary) {
      parts.push(`<div class="summary">${this._esc(a.summary)}</div>`);
    }

    // Rating
    if (a.rating) {
      const r = a.rating;
      parts.push(`<h2>📊 Rating</h2><div class="rating-grid">`);
      for (const [key, val] of Object.entries(r)) {
        const score = typeof val === 'number' ? val.toFixed(1) : val;
        const cls = key === 'overall' ? 'rating-card overall' : 'rating-card';
        parts.push(`<div class="${cls}"><div class="score" style="color:${scoreColor(Number(val))}">${score}</div><div class="label">${key}</div></div>`);
      }
      parts.push(`</div>`);
    }

    // Bugs
    if (a.bugs && a.bugs.length > 0) {
      parts.push(`<h2>🐛 Bugs (${a.bugs.length})</h2>`);
      for (const bug of a.bugs) {
        parts.push(`<div class="bug">
  <span class="badge ${bug.severity}">${bug.severity.toUpperCase()}</span>
  <span class="line-no"> Line ${bug.line}</span>
  <div>${this._esc(bug.description)}</div>
  <div class="fix">💡 ${this._esc(bug.suggested_fix)}</div>
</div>`);
      }
    }

    // Missing logic
    if (a.missing_logic && a.missing_logic.length > 0) {
      parts.push(`<h2>⚠️ Missing Logic (${a.missing_logic.length})</h2>`);
      for (const m of a.missing_logic) {
        parts.push(`<div class="missing">
  <div>${this._esc(m.description)}</div>
  <div class="line-no">${this._esc(m.location)}</div>
</div>`);
      }
    }

    if (parts.length === 0) {
      parts.push('<p class="empty">Analysis data is empty.</p>');
    }
    return parts.join('\n');
  }

  private _esc(s: string): string {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
}

interface AnalysisResult {
  bugs?: Array<{ line: number; severity: string; description: string; suggested_fix: string }>;
  missing_logic?: Array<{ description: string; location: string }>;
  rating?: Record<string, number>;
  summary?: string;
}
