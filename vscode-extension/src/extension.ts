/**
 * extension.ts — Bujji Code Copilot VS Code Extension
 *
 * On activation:
 *  1. Starts a local WebSocket server on 127.0.0.1 (random free port)
 *  2. Generates a one-time UUID auth token
 *  3. Writes { port, token } to %LOCALAPPDATA%\Bujji\copilot_bridge.json
 *     so the Python bridge client knows where to connect
 *  4. Handles authenticated WS commands from Bujji backend
 */

import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import * as os from 'os';
import { WebSocketServer, WebSocket } from 'ws';
import * as crypto from 'crypto';
import { getActiveContext, openFile, applyEdit, runTask } from './bridge';
import { AnalysisPanel } from './panel';

// ─── Global state ─────────────────────────────────────────────────────────────
let wss: WebSocketServer | null = null;
let bridgeToken: string = '';
let statusBarItem: vscode.StatusBarItem;

// Path where port+token are written for Python to read
function getBridgeFilePath(): string {
  const localApp = process.env['LOCALAPPDATA'] ?? path.join(os.homedir(), 'AppData', 'Local');
  const bujjiDir = path.join(localApp, 'Bujji');
  fs.mkdirSync(bujjiDir, { recursive: true });
  return path.join(bujjiDir, 'copilot_bridge.json');
}

// ─── Activation ──────────────────────────────────────────────────────────────
export function activate(context: vscode.ExtensionContext): void {
  console.log('[BujjiCopilot] Activating extension...');

  // Status bar indicator
  statusBarItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
  statusBarItem.text = '$(loading~spin) Bujji: Starting bridge...';
  statusBarItem.show();
  context.subscriptions.push(statusBarItem);

  // Register panel command
  context.subscriptions.push(
    vscode.commands.registerCommand('bujjiCopilot.showPanel', () => {
      AnalysisPanel.show(context.extensionUri);
    })
  );

  // Start WebSocket server
  startBridge(context);
}

function startBridge(context: vscode.ExtensionContext): void {
  bridgeToken = crypto.randomUUID();

  // Port 0 = OS assigns a random free port
  wss = new WebSocketServer({ host: '127.0.0.1', port: 0 });

  wss.on('listening', () => {
    const addr = wss!.address() as { port: number };
    const port = addr.port;

    // Write bridge file
    const bridgeFile = getBridgeFilePath();
    fs.writeFileSync(bridgeFile, JSON.stringify({ port, token: bridgeToken }), 'utf-8');

    console.log(`[BujjiCopilot] Bridge listening on 127.0.0.1:${port}`);
    statusBarItem.text = `$(plug) Bujji Copilot :${port}`;
    statusBarItem.tooltip = `Bujji bridge active on port ${port}`;
  });

  wss.on('connection', (ws: WebSocket) => {
    console.log('[BujjiCopilot] Client connected');

    ws.on('message', async (raw: Buffer) => {
      let msg: { id?: string; token?: string; command?: string; args?: unknown };
      try {
        msg = JSON.parse(raw.toString());
      } catch {
        ws.send(JSON.stringify({ error: 'invalid_json' }));
        return;
      }

      // ── Auth ───────────────────────────────────────────────────────────────
      if (msg.token !== bridgeToken) {
        ws.send(JSON.stringify({ id: msg.id, error: 'unauthorized' }));
        return;
      }

      // ── Dispatch ───────────────────────────────────────────────────────────
      const { id, command, args } = msg;
      try {
        let result: unknown;
        switch (command) {
          case 'getActiveContext':
            result = await getActiveContext();
            break;
          case 'openFile': {
            const a = args as { path: string; line?: number };
            result = await openFile(a.path, a.line);
            break;
          }
          case 'applyEdit': {
            const a = args as { edits: Array<{ range: { startLine: number; startCol: number; endLine: number; endCol: number }; newText: string }>; filePath?: string };
            result = await applyEdit(a.edits, a.filePath);
            break;
          }
          case 'runTask': {
            const a = args as { command: string; cwd?: string };
            result = await runTask(a.command, a.cwd);
            break;
          }
          case 'showAnalysis': {
            const a = args as { analysis: object };
            AnalysisPanel.show(context.extensionUri);
            AnalysisPanel.update(a.analysis);
            result = { ok: true };
            break;
          }
          default:
            result = { error: `unknown_command: ${command}` };
        }
        ws.send(JSON.stringify({ id, result }));
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        ws.send(JSON.stringify({ id, error: message }));
      }
    });

    ws.on('close', () => console.log('[BujjiCopilot] Client disconnected'));
    ws.on('error', (e) => console.error('[BujjiCopilot] WS error:', e));
  });

  wss.on('error', (err) => {
    console.error('[BujjiCopilot] Server error:', err);
    statusBarItem.text = '$(error) Bujji Copilot: Error';
    vscode.window.showErrorMessage(`Bujji Copilot bridge error: ${err.message}`);
  });

  context.subscriptions.push({ dispose: () => stopBridge() });
}

function stopBridge(): void {
  if (wss) {
    wss.close();
    wss = null;
  }
  // Clean up bridge file
  try { fs.unlinkSync(getBridgeFilePath()); } catch { /* ignore */ }
}

export function deactivate(): void {
  stopBridge();
}
