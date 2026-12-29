/**
 * orb/main.js -- Electron Main Process for Bujji Siri-Style Animated Orb Overlay.
 *
 * Characteristics:
 *   - 360x360 square, transparent, frameless, non-focusable, click-through.
 *   - Positioned at bottom-center of primary display workArea.
 *   - alwaysOnTop: true ('screen-saver' level), skipTaskbar: true, no shadow.
 *   - Zero CPU while idle: win.hide() when idle, win.showInactive() when active.
 *   - Single instance lock: exits quietly on duplicate launch.
 *   - Repositions dynamically on display metrics changes.
 */

const {
  app,
  BrowserWindow,
  Menu,
  Tray,
  ipcMain,
  nativeImage,
  powerMonitor,
  screen,
  shell,
} = require('electron');
const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');

// Enforce single instance lock (with brief retry in case --restart just terminated previous instance)
let gotTheLock = app.requestSingleInstanceLock();
if (!gotTheLock) {
  const deadline = Date.now() + 900;
  while (!gotTheLock && Date.now() < deadline) {
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 150);
    gotTheLock = app.requestSingleInstanceLock();
  }
}
if (!gotTheLock) {
  app.quit();
  process.exit(0);
}

let mainWindow = null;
let approvalWindow = null;
let textInputWindow = null;
let tray = null;
let wsStatus = 'connecting';
let orbState = 'idle';
let orbVersion = '';
let isQuitting = false;
let recreateTimer = null;
let healthTimer = null;

const PROJECT_ROOT = path.resolve(__dirname, '..');
const LOGS_DIR = path.join(PROJECT_ROOT, 'Bujji', 'logs');
const ORB_LOG_PATH = path.join(LOGS_DIR, 'orb.log');
const ORB_DISABLED_FLAG = path.join(LOGS_DIR, 'orb.disabled');
const START_BAT = path.join(PROJECT_ROOT, 'start_bujji.bat');
const STOP_BAT = path.join(PROJECT_ROOT, 'stop_bujji.bat');
const TRAY_ICON_PATH = path.join(__dirname, 'assets', 'tray-icon.png');

const IS_DEMO_MODE = process.argv.includes('--demo') || process.env.BUJJI_ORB_DEMO === '1';
const NO_TRAY_MODE = process.argv.includes('--no-tray') || process.env.BUJJI_ORB_NO_TRAY === '1';

const WINDOW_SIZE = 180;
const BOTTOM_MARGIN = 18;
const RIGHT_MARGIN = 18;

function logOrb(level, message) {
  try {
    fs.mkdirSync(LOGS_DIR, { recursive: true });
    if (fs.existsSync(ORB_LOG_PATH)) {
      const stat = fs.statSync(ORB_LOG_PATH);
      if (stat.size > 1024 * 1024) {
        const rotated = `${ORB_LOG_PATH}.1`;
        try { fs.rmSync(rotated, { force: true }); } catch (_) {}
        try { fs.renameSync(ORB_LOG_PATH, rotated); } catch (_) {}
      }
    }
    const ts = new Date().toISOString();
    fs.appendFileSync(ORB_LOG_PATH, `${ts} [${level}] ${message}\n`, 'utf8');
  } catch (_) {
    // Logging must never crash the overlay
  }
}

process.on('uncaughtException', (err) => {
  logOrb('ERROR', `uncaughtException: ${err && err.stack ? err.stack : String(err)}`);
});

process.on('unhandledRejection', (reason) => {
  logOrb('ERROR', `unhandledRejection: ${reason && reason.stack ? reason.stack : String(reason)}`);
});

function runDetachedBat(batPath, args = []) {
  if (!fs.existsSync(batPath)) return;
  const quotedArgs = args.map((a) => `"${a}"`).join(' ');
  const fullCmd = quotedArgs ? `"${batPath}" ${quotedArgs}` : `"${batPath}"`;
  const child = spawn('cmd.exe', ['/d', '/s', '/c', `"${fullCmd}"`], {
    cwd: PROJECT_ROOT,
    detached: true,
    stdio: 'ignore',
    windowsHide: true,
    windowsVerbatimArguments: true,
  });
  child.unref();
}

function getStatusText() {
  if (wsStatus !== 'connected') {
    return 'Status: Waiting for Bujji backend...';
  }
  const labels = {
    idle: 'Status: Standby — Say "Bujji"',
    listening: 'Status: Listening...',
    thinking: 'Status: Thinking...',
    acting: 'Status: Working...',
    speaking: 'Status: Speaking...',
    error: 'Status: Error',
  };
  return labels[orbState] || `Status: ${orbState}`;
}

function updateTrayUI() {
  if (!tray || tray.isDestroyed()) return;
  const statusLine = getStatusText();
  const verLine = orbVersion ? `\nBuild: ${orbVersion}` : '';
  tray.setToolTip(`Bujji AI\n${statusLine}${verLine}`);
  const menu = Menu.buildFromTemplate([
    { label: orbVersion ? `Bujji AI (${orbVersion})` : 'Bujji AI — Voice Assistant', enabled: false },
    { label: statusLine, enabled: false },
    { type: 'separator' },
    {
      label: 'Type Command to Bujji',
      click: () => {
        showTextInputWindow();
      },
    },
    {
      label: 'Preview Orb (4s)',
      click: () => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.showInactive();
          mainWindow.webContents.send('orb-preview');
        }
      },
    },
    {
      label: 'Open Logs Folder',
      click: () => {
        try {
          fs.mkdirSync(LOGS_DIR, { recursive: true });
          shell.openPath(LOGS_DIR);
        } catch (_) {
          // ignore
        }
      },
    },
    { type: 'separator' },
    {
      label: 'Restart Bujji',
      click: () => {
        runDetachedBat(START_BAT, ['--restart']);
      },
    },
    {
      label: 'Quit Bujji (Orb + Backend)',
      click: () => {
        isQuitting = true;
        logOrb('INFO', 'User requested Quit Bujji (Orb + Backend)');
        runDetachedBat(STOP_BAT, ['--backend-only', '--pause']);
        setTimeout(() => app.quit(), 250);
      },
    },
    {
      label: 'Close Orb Overlay Only',
      click: () => {
        isQuitting = true;
        logOrb('INFO', 'User requested Close Orb Overlay Only');
        try {
          fs.mkdirSync(LOGS_DIR, { recursive: true });
          fs.writeFileSync(ORB_DISABLED_FLAG, '1', 'utf8');
        } catch (_) {}
        app.quit();
      },
    },
  ]);
  tray.setContextMenu(menu);
}

function createTray() {
  if (IS_DEMO_MODE || NO_TRAY_MODE) return;

  let icon = nativeImage.createEmpty();
  if (fs.existsSync(TRAY_ICON_PATH)) {
    icon = nativeImage.createFromPath(TRAY_ICON_PATH);
  }
  tray = new Tray(icon);
  updateTrayUI();
  tray.on('double-click', () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.showInactive();
      mainWindow.webContents.send('orb-preview');
    }
  });
}

function calculatePosition() {
  const primaryDisplay = screen.getPrimaryDisplay();
  const { width: screenWidth, height: screenHeight, x: screenX, y: screenY } = primaryDisplay.workArea;

  // Compact bottom-right corner overlay so center-screen content is never blocked
  const x = Math.round(screenX + screenWidth - WINDOW_SIZE - RIGHT_MARGIN);
  const y = Math.round(screenY + screenHeight - WINDOW_SIZE - BOTTOM_MARGIN);
  return { x, y };
}

function scheduleWindowRecreate(reason, delayMs = 400) {
  if (isQuitting || recreateTimer) return;
  logOrb('WARN', `Scheduling orb window recreate (${reason}) in ${delayMs}ms`);
  recreateTimer = setTimeout(() => {
    recreateTimer = null;
    if (isQuitting) return;
    if (!mainWindow || mainWindow.isDestroyed()) {
      createWindow();
    }
  }, delayMs);
}

function createWindow() {
  if (mainWindow && !mainWindow.isDestroyed()) {
    return mainWindow;
  }
  const { x, y } = calculatePosition();

  mainWindow = new BrowserWindow({
    width: WINDOW_SIZE,
    height: WINDOW_SIZE,
    x: x,
    y: y,
    transparent: true,
    frame: false,
    focusable: false,
    skipTaskbar: true,
    hasShadow: false,
    resizable: false,
    alwaysOnTop: true,
    show: false, // Starts hidden until active state arrives
    backgroundColor: '#00000000',
    webPreferences: {
      nodeIntegration: true,
      contextIsolation: false,
      backgroundThrottling: false, // Ensures smooth animations even when un-focused
    },
  });

  mainWindow.setAlwaysOnTop(true, 'screen-saver');
  mainWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });

  // Completely click-through (no mouse forwarding overhead)
  mainWindow.setIgnoreMouseEvents(true);

  const orbQuery = IS_DEMO_MODE ? { demo: '1' } : {};
  if (process.env.BUJJI_ORB_AUTH === '1' && process.env.BUJJI_ORB_TOKEN) {
    orbQuery.token = process.env.BUJJI_ORB_TOKEN;
  }
  mainWindow.loadFile(path.join(__dirname, 'index.html'), Object.keys(orbQuery).length ? { query: orbQuery } : {});
  logOrb('INFO', `Created orb BrowserWindow (${WINDOW_SIZE}x${WINDOW_SIZE}) at (${x}, ${y}) demo=${IS_DEMO_MODE}`);

  mainWindow.webContents.on('render-process-gone', (_event, details) => {
    logOrb('ERROR', `render-process-gone: reason=${details && details.reason} exitCode=${details && details.exitCode}`);
    try {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.destroy();
      }
    } catch (_) {}
    mainWindow = null;
    if (!IS_DEMO_MODE) {
      scheduleWindowRecreate('render-process-gone', 400);
    }
  });

  mainWindow.on('unresponsive', () => {
    logOrb('WARN', 'mainWindow became unresponsive; reloading renderer');
    try {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.reloadIgnoringCache();
      }
    } catch (err) {
      logOrb('ERROR', `Reload on unresponsive failed: ${err}`);
    }
  });

  mainWindow.on('closed', () => {
    logOrb('INFO', `mainWindow closed (isQuitting=${isQuitting})`);
    mainWindow = null;
    if (!isQuitting && !IS_DEMO_MODE) {
      scheduleWindowRecreate('window-closed', 400);
    }
  });

  return mainWindow;
}

function createApprovalWindow() {
  if (approvalWindow && !approvalWindow.isDestroyed()) {
    return approvalWindow;
  }
  const primaryDisplay = screen.getPrimaryDisplay();
  const { width: screenWidth, height: screenHeight, x: screenX, y: screenY } = primaryDisplay.workArea;
  const cardW = 340;
  const cardH = 190;
  const x = Math.round(screenX + screenWidth - cardW - RIGHT_MARGIN);
  const y = Math.round(screenY + screenHeight - WINDOW_SIZE - BOTTOM_MARGIN - cardH - 12);

  approvalWindow = new BrowserWindow({
    width: cardW,
    height: cardH,
    x,
    y,
    transparent: true,
    frame: false,
    resizable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'approval_preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  approvalWindow.setAlwaysOnTop(true, 'screen-saver');
  approvalWindow.loadFile(path.join(__dirname, 'approval.html'));
  approvalWindow.on('closed', () => {
    approvalWindow = null;
  });
  return approvalWindow;
}

ipcMain.on('approval-request', (_event, payload) => {
  const win = createApprovalWindow();
  const deliver = () => {
    if (win && !win.isDestroyed()) {
      win.webContents.send('approval-request', payload);
      win.showInactive();
      win.setAlwaysOnTop(true, 'screen-saver');
    }
  };
  if (win.webContents.isLoading()) {
    win.webContents.once('did-finish-load', deliver);
  } else {
    deliver();
  }
});

ipcMain.on('approval-decision', (_event, payload) => {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('ws-send-json', payload);
  }
  if (approvalWindow && !approvalWindow.isDestroyed()) {
    approvalWindow.hide();
  }
});

function createTextInputWindow() {
  if (textInputWindow && !textInputWindow.isDestroyed()) {
    return textInputWindow;
  }
  const primaryDisplay = screen.getPrimaryDisplay();
  const { width: screenWidth, height: screenHeight, x: screenX, y: screenY } = primaryDisplay.workArea;
  const boxW = 360;
  const boxH = 54;
  const x = Math.round(screenX + screenWidth - boxW - RIGHT_MARGIN);
  const y = Math.round(screenY + screenHeight - WINDOW_SIZE - BOTTOM_MARGIN - boxH - 12);

  textInputWindow = new BrowserWindow({
    width: boxW,
    height: boxH,
    x,
    y,
    transparent: true,
    frame: false,
    resizable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'text_preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  textInputWindow.setAlwaysOnTop(true, 'screen-saver');
  textInputWindow.loadFile(path.join(__dirname, 'text_input.html'));
  textInputWindow.on('closed', () => {
    textInputWindow = null;
  });
  return textInputWindow;
}

function showTextInputWindow() {
  const win = createTextInputWindow();
  const focusIt = () => {
    if (win && !win.isDestroyed()) {
      win.show();
      win.focus();
      win.setAlwaysOnTop(true, 'screen-saver');
      win.webContents.send('orb-text-focus');
    }
  };
  if (win.webContents.isLoading()) {
    win.webContents.once('did-finish-load', focusIt);
  } else {
    focusIt();
  }
}

ipcMain.on('orb-text-submit', (_event, payload) => {
  const text = String((payload && payload.text) || '').trim();
  if (!text || text.length > 500) return;
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('ws-send-json', { type: 'text.submit', text });
  }
});

ipcMain.on('orb-text-hide', () => {
  if (textInputWindow && !textInputWindow.isDestroyed()) {
    textInputWindow.hide();
  }
});

ipcMain.on('approval-kill', (_event, payload) => {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('ws-send-json', payload);
  }
  if (approvalWindow && !approvalWindow.isDestroyed()) {
    approvalWindow.hide();
  }
});

// IPC Visibility handlers: win.hide() on idle, win.showInactive() on active
ipcMain.on('orb-hide', () => {
  if (mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible()) {
    mainWindow.hide();
  }
});

ipcMain.on('orb-show', () => {
  if (!mainWindow || mainWindow.isDestroyed()) {
    createWindow();
  }
  if (mainWindow && !mainWindow.isDestroyed()) {
    if (!mainWindow.isVisible()) {
      mainWindow.showInactive();
    }
    mainWindow.setAlwaysOnTop(true, 'screen-saver');
    mainWindow.moveTop();
  }
});

ipcMain.on('orb-ws-status', (_event, status) => {
  const next = status || 'disconnected';
  if (next !== wsStatus) {
    logOrb('INFO', `wsStatus ${wsStatus} -> ${next}`);
  }
  wsStatus = next;
  updateTrayUI();
});

ipcMain.on('orb-state', (_event, state) => {
  orbState = state || 'idle';
  updateTrayUI();
});

ipcMain.on('orb-version', (_event, versionLabel) => {
  orbVersion = String(versionLabel || '').trim();
  logOrb('INFO', `orbVersion=${orbVersion}`);
  updateTrayUI();
});

ipcMain.on('orb-renderer-log', (_event, payload) => {
  if (payload && payload.message) {
    logOrb(payload.level || 'WARN', `[renderer] ${payload.message}`);
  }
});

app.on('second-instance', () => {
  logOrb('INFO', 'second-instance signal received; ensuring orb window is healthy');
  if (!mainWindow || mainWindow.isDestroyed()) {
    createWindow();
  }
  if (orbState !== 'idle' && mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.showInactive();
    mainWindow.setAlwaysOnTop(true, 'screen-saver');
    mainWindow.moveTop();
  }
});

app.on('child-process-gone', (_event, details) => {
  logOrb('ERROR', `child-process-gone: type=${details && details.type} reason=${details && details.reason}`);
  if (!isQuitting && !IS_DEMO_MODE && (!mainWindow || mainWindow.isDestroyed())) {
    scheduleWindowRecreate('child-process-gone', 500);
  }
});

app.on('before-quit', () => {
  isQuitting = true;
  if (healthTimer) {
    clearInterval(healthTimer);
    healthTimer = null;
  }
});

app.whenReady().then(() => {
  try { fs.rmSync(ORB_DISABLED_FLAG, { force: true }); } catch (_) {}
  logOrb('INFO', `Electron orb app ready (pid=${process.pid})`);
  createWindow();
  createTray();

  // Reposition on display change
  screen.on('display-metrics-changed', () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      const pos = calculatePosition();
      mainWindow.setPosition(pos.x, pos.y);
    }
  });

  powerMonitor.on('resume', () => {
    logOrb('INFO', 'System resume detected; verifying orb window');
    if (!mainWindow || mainWindow.isDestroyed()) {
      createWindow();
    } else {
      const pos = calculatePosition();
      mainWindow.setPosition(pos.x, pos.y);
    }
  });

  // Self-healing health check in tray mode
  if (!IS_DEMO_MODE && !NO_TRAY_MODE) {
    healthTimer = setInterval(() => {
      if (!isQuitting && (!mainWindow || mainWindow.isDestroyed())) {
        logOrb('WARN', 'Health check found missing orb window; recreating');
        createWindow();
      }
    }, 10000);
  }
});

app.on('window-all-closed', () => {
  if (IS_DEMO_MODE || NO_TRAY_MODE || isQuitting) {
    if (process.platform !== 'darwin') {
      app.quit();
    }
  } else {
    logOrb('WARN', 'window-all-closed suppressed to keep orb tray alive and self-healing');
    scheduleWindowRecreate('window-all-closed', 500);
  }
});
