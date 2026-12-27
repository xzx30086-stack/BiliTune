const { app, BrowserWindow, clipboard, ipcMain, dialog, Menu, shell } = require('electron');
const path = require('path');
const { spawn } = require('child_process');
const crypto = require('crypto');
const http = require('http');
const net = require('net');
const fs = require('fs');

const DEFAULT_BACKEND_PORT = Number(process.env.BILITUNE_PORT || '18765') || 18765;
const BACKEND_AUTH_TOKEN =
  (process.env.BILITUNE_AUTH_TOKEN || '').trim() || crypto.randomBytes(24).toString('hex');
const isDev = process.argv.includes('--dev');
const MAX_LOG_FILE_BYTES = 2 * 1024 * 1024;

let activeBackendPort = DEFAULT_BACKEND_PORT;
let activeBackendUrl = `http://127.0.0.1:${activeBackendPort}`;
let mainWindow = null;
let backendProcess = null;
let backendExitCode = null;
let clipboardTimer = null;
let clipboardWatchEnabled = true;
let lastClipboardText = '';
const backendLogBuffer = [];

const BILI_CLIPBOARD_RE =
  /(?:https?:\/\/)?(?:(?:www\.|m\.)?bilibili\.com\/(?:video\/(?:BV1[0-9A-Za-z]{9}|av\d+)|(?:medialist\/detail|list)\/ml\d+)|space\.bilibili\.com\/\d+\/(?:favlist\?[^\s#]*\bfid=\d+|channel\/collectiondetail\?[^\s#]*\bsid=\d+|lists\/\d+)|b23\.tv\/[0-9A-Za-z]+)|\bBV1[0-9A-Za-z]{9}\b/i;

function stopClipboardWatcher() {
  if (clipboardTimer) {
    clearInterval(clipboardTimer);
    clipboardTimer = null;
  }
}

function startClipboardWatcher() {
  stopClipboardWatcher();
  if (!clipboardWatchEnabled) {
    return;
  }
  try {
    lastClipboardText = (clipboard.readText() || '').trim();
  } catch {
    lastClipboardText = '';
  }
  clipboardTimer = setInterval(() => {
    if (!clipboardWatchEnabled || !mainWindow || mainWindow.isDestroyed()) {
      return;
    }
    try {
      const current = (clipboard.readText() || '').trim();
      if (!current || current === lastClipboardText) {
        return;
      }
      lastClipboardText = current;
      if (current.length <= 500 && BILI_CLIPBOARD_RE.test(current)) {
        mainWindow.webContents.send('clipboard:bili-link', current);
      }
    } catch {
      // ignore clipboard read errors
    }
  }, 1500);
}

function getLogFilePath() {
  if (app.isPackaged) {
    return path.join(app.getPath('userData'), 'electron.log');
  }
  return path.join(path.resolve(__dirname, '..'), '.bilitune_data', 'electron.log');
}

function appendLog(line) {
  const entry = `[${new Date().toISOString()}] ${line}`;
  console.log(entry);
  try {
    const logPath = getLogFilePath();
    fs.mkdirSync(path.dirname(logPath), { recursive: true });
    try {
      const stat = fs.statSync(logPath);
      if (stat.size >= MAX_LOG_FILE_BYTES) {
        const rotated = `${logPath}.1`;
        if (fs.existsSync(rotated)) {
          fs.unlinkSync(rotated);
        }
        fs.renameSync(logPath, rotated);
      }
    } catch {
      // log file does not exist yet
    }
    fs.appendFileSync(logPath, entry + '\n', 'utf8');
  } catch {
    // ignore log write errors
  }
}

function pushBackendLog(line) {
  backendLogBuffer.push(line);
  if (backendLogBuffer.length > 60) {
    backendLogBuffer.shift();
  }
  appendLog(`[Backend] ${line}`);
}

process.on('uncaughtException', (err) => {
  appendLog(`[Main uncaughtException] ${err?.stack || err}`);
});

process.on('unhandledRejection', (reason) => {
  appendLog(`[Main unhandledRejection] ${reason?.stack || reason}`);
});

function escapeHtml(text) {
  return String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function buildLoadingHtml() {
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <title>BiliTune · 启动中</title>
  <style>
    body {
      margin: 0;
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
      background: #f8fafc;
      color: #0f172a;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    }
    .card {
      text-align: center;
      padding: 32px 40px;
      background: #ffffff;
      border: 1px solid #e2e8f0;
      border-radius: 16px;
      box-shadow: 0 4px 20px rgba(15, 23, 42, 0.06);
    }
    .spinner {
      width: 36px;
      height: 36px;
      margin: 0 auto 16px;
      border: 3px solid #fbcfe8;
      border-top-color: #db2777;
      border-radius: 50%;
      animation: spin 0.8s linear infinite;
    }
    @keyframes spin { to { transform: rotate(360deg); } }
    h2 { margin: 0 0 8px; font-size: 16px; }
    p { margin: 0; font-size: 13px; color: #64748b; }
  </style>
</head>
<body>
  <div class="card">
    <div class="spinner"></div>
    <h2>正在启动 BiliTune 本地服务引擎…</h2>
    <p>首次启动可能需要几秒钟，请稍候</p>
  </div>
</body>
</html>`;
}

function buildErrorHtml(title, detail) {
  const logsText = backendLogBuffer.slice(-25).join('\n') || '（暂无后端日志输出）';
  const logPath = getLogFilePath();
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <title>BiliTune · 启动诊断</title>
  <style>
    body {
      margin: 0;
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
      background: #f8fafc;
      color: #0f172a;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      padding: 24px;
      box-sizing: border-box;
    }
    .card {
      max-width: 760px;
      width: 100%;
      background: #ffffff;
      border: 1px solid #fecaca;
      border-radius: 16px;
      padding: 24px 28px;
      box-shadow: 0 4px 24px rgba(15, 23, 42, 0.08);
    }
    h1 { margin: 0 0 10px; font-size: 18px; color: #b91c1c; }
    p { margin: 0 0 12px; font-size: 13px; color: #334155; line-height: 1.6; }
    .meta { font-size: 12px; color: #64748b; margin-bottom: 10px; }
    pre {
      margin: 0;
      background: #0f172a;
      color: #e2e8f0;
      padding: 14px;
      border-radius: 10px;
      font-size: 12px;
      line-height: 1.5;
      overflow: auto;
      max-height: 300px;
      white-space: pre-wrap;
      word-break: break-word;
    }
  </style>
</head>
<body>
  <div class="card">
    <h1>${escapeHtml(title)}</h1>
    <p>${escapeHtml(detail)}</p>
    <div class="meta">后端退出码：${escapeHtml(backendExitCode === null ? '仍在运行或未启动' : String(backendExitCode))} ｜ 日志文件：${escapeHtml(logPath)} ｜ 可按 F12 打开开发者工具</div>
    <pre>${escapeHtml(logsText)}</pre>
  </div>
</body>
</html>`;
}

function checkPortFree(port) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.once('error', () => resolve(false));
    server.once('listening', () => {
      server.close(() => resolve(true));
    });
    server.listen(port, '127.0.0.1');
  });
}

function findFreePort(preferredPort) {
  return new Promise(async (resolve) => {
    if (await checkPortFree(preferredPort)) {
      resolve(preferredPort);
      return;
    }
    const server = net.createServer();
    server.once('error', () => resolve(preferredPort));
    server.once('listening', () => {
      const addr = server.address();
      const chosen = typeof addr === 'object' && addr ? addr.port : preferredPort;
      server.close(() => resolve(chosen));
    });
    server.listen(0, '127.0.0.1');
  });
}

function checkHttpReachable(url) {
  return new Promise((resolve) => {
    const req = http.get(url, (res) => {
      res.resume();
      resolve(res.statusCode >= 200 && res.statusCode < 500);
    });
    req.on('error', () => resolve(false));
    req.setTimeout(800, () => {
      req.destroy();
      resolve(false);
    });
  });
}

function checkBackendHealth(baseUrl = activeBackendUrl) {
  return new Promise((resolve) => {
    const req = http.get(`${baseUrl}/api/health`, (res) => {
      let body = '';
      res.setEncoding('utf8');
      res.on('data', (chunk) => {
        body += chunk;
      });
      res.on('end', () => {
        if (res.statusCode !== 200) {
          resolve(false);
          return;
        }
        try {
          const parsed = JSON.parse(body);
          resolve(parsed?.status === 'ok' && parsed?.app === 'bilitune');
        } catch {
          resolve(false);
        }
      });
    });
    req.on('error', () => resolve(false));
    req.setTimeout(1000, () => {
      req.destroy();
      resolve(false);
    });
  });
}

async function ensureBackendStarted() {
  if (backendProcess && !backendProcess.killed && (await checkBackendHealth(activeBackendUrl))) {
    appendLog('Managed backend already healthy on ' + activeBackendUrl);
    return true;
  }

  activeBackendPort = await findFreePort(DEFAULT_BACKEND_PORT);
  activeBackendUrl = `http://127.0.0.1:${activeBackendPort}`;

  backendExitCode = null;
  const projectRoot = path.resolve(__dirname, '..');
  const frontendDist = app.isPackaged
    ? path.join(process.resourcesPath, 'frontend_dist')
    : path.join(projectRoot, 'frontend', 'dist');
  let cmd = '';
  let args = [];
  let cwd = projectRoot;
  const portStr = String(activeBackendPort);
  const extraEnv = {
    BILITUNE_PORT: portStr,
    BILITUNE_AUTH_TOKEN: BACKEND_AUTH_TOKEN,
    BILITUNE_FRONTEND_DIST: frontendDist,
    PYTHONUTF8: '1',
  };

  if (app.isPackaged) {
    const sidecarExe = process.platform === 'win32'
      ? path.join(process.resourcesPath, 'backend', 'bilitune-backend.exe')
      : path.join(process.resourcesPath, 'backend', 'bilitune-backend');
    cmd = sidecarExe;
    args = ['--port', portStr];
    cwd = path.dirname(sidecarExe);
    extraEnv.BILITUNE_DATA_DIR = path.join(app.getPath('userData'), 'data');
    extraEnv.BILITUNE_BUNDLED_BIN_DIR = path.join(process.resourcesPath, 'bin');
    try {
      extraEnv.BILITUNE_DEFAULT_OUTPUT_DIR = path.join(app.getPath('music'), 'BiliTune');
    } catch {
      // fallback to backend default logic
    }
  } else {
    const venvPyWin = path.join(projectRoot, 'backend', '.venv', 'Scripts', 'python.exe');
    const venvPyUnix = path.join(projectRoot, 'backend', '.venv', 'bin', 'python');
    cmd = fs.existsSync(venvPyWin) ? venvPyWin : (fs.existsSync(venvPyUnix) ? venvPyUnix : 'python');
    args = ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', portStr];
    cwd = path.join(projectRoot, 'backend');
  }

  appendLog(`Spawning backend: ${cmd} ${args.join(' ')} (cwd=${cwd})`);
  backendProcess = spawn(cmd, args, {
    cwd,
    env: {
      ...process.env,
      ...extraEnv,
    },
    windowsHide: true,
  });

  backendProcess.on('error', (err) => {
    pushBackendLog(`spawn error: ${err.message}`);
  });
  backendProcess.on('exit', (code, signal) => {
    backendExitCode = code;
    pushBackendLog(`process exited with code=${code}, signal=${signal}`);
  });
  backendProcess.stdout?.on('data', (data) => {
    const text = data.toString().trim();
    if (text) pushBackendLog(text);
  });
  backendProcess.stderr?.on('data', (data) => {
    const text = data.toString().trim();
    if (text) pushBackendLog(text);
  });

  for (let i = 0; i < 40; i++) {
    if (await checkBackendHealth(activeBackendUrl)) {
      appendLog('Backend health check passed on ' + activeBackendUrl);
      return true;
    }
    if (backendExitCode !== null) {
      break;
    }
    await new Promise((r) => setTimeout(r, 300));
  }
  appendLog('Backend failed to start within timeout.');
  return false;
}

function stopBackend() {
  if (backendProcess && !backendProcess.killed) {
    try {
      if (process.platform === 'win32') {
        spawn('taskkill', ['/pid', String(backendProcess.pid), '/f', '/t'], { windowsHide: true });
      } else {
        backendProcess.kill('SIGTERM');
      }
    } catch (e) {
      appendLog(`Failed to stop backend: ${e}`);
    }
    backendProcess = null;
  }
}

async function createWindow() {
  const iconFile = path.join(
    __dirname,
    '..',
    'resources',
    'icons',
    process.platform === 'win32' ? 'icon.ico' : 'icon.png',
  );
  mainWindow = new BrowserWindow({
    width: 1360,
    height: 860,
    minWidth: 1024,
    minHeight: 680,
    title: 'BiliTune (哔哩拾音)',
    icon: fs.existsSync(iconFile) ? iconFile : undefined,
    autoHideMenuBar: true,
    backgroundColor: '#f8fafc',
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  // 保障全应用标准编辑快捷键（复制/粘贴/剪切/全选/撤销）始终生效
  const editMenu = Menu.buildFromTemplate([
    {
      label: '编辑',
      submenu: [
        { role: 'undo', label: '撤销' },
        { role: 'redo', label: '重做' },
        { type: 'separator' },
        { role: 'cut', label: '剪切' },
        { role: 'copy', label: '复制' },
        { role: 'paste', label: '粘贴' },
        { role: 'selectAll', label: '全选' },
      ],
    },
  ]);
  Menu.setApplicationMenu(editMenu);

  // 为所有可编辑输入框及选中文本提供原生中文右键菜单（剪切/复制/粘贴/全选）
  mainWindow.webContents.on('context-menu', (_event, params) => {
    const template = [];
    if (params.isEditable) {
      template.push(
        { role: 'undo', label: '撤销', enabled: params.editFlags.canUndo },
        { role: 'redo', label: '重做', enabled: params.editFlags.canRedo },
        { type: 'separator' },
        { role: 'cut', label: '剪切', enabled: params.editFlags.canCut },
        { role: 'copy', label: '复制', enabled: params.editFlags.canCopy },
        { role: 'paste', label: '粘贴', enabled: params.editFlags.canPaste },
        { type: 'separator' },
        { role: 'selectAll', label: '全选', enabled: params.editFlags.canSelectAll },
      );
    } else if (params.selectionText && params.selectionText.trim()) {
      template.push(
        { role: 'copy', label: '复制' },
        { role: 'selectAll', label: '全选' },
      );
    }
    if (template.length > 0) {
      Menu.buildFromTemplate(template).popup({ window: mainWindow });
    }
  });

  mainWindow.webContents.on('before-input-event', (_event, input) => {
    if (
      input.type === 'keyDown' &&
      (input.key === 'F12' || (input.control && input.shift && input.key.toLowerCase() === 'i'))
    ) {
      mainWindow?.webContents.toggleDevTools();
    }
  });

  mainWindow.webContents.on('console-message', (_event, level, message, line, sourceId) => {
    appendLog(`[Renderer console:${level}] ${message} (${sourceId}:${line})`);
  });

  mainWindow.webContents.on('did-fail-load', (_event, errorCode, errorDescription, validatedURL) => {
    appendLog(`[Renderer did-fail-load] code=${errorCode} desc=${errorDescription} url=${validatedURL}`);
    if (validatedURL && validatedURL.startsWith('http')) {
      const errHtml = buildErrorHtml(
        '页面加载失败',
        `无法加载地址 ${validatedURL}：${errorDescription} (${errorCode})`,
      );
      mainWindow?.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(errHtml)}`);
    }
  });

  mainWindow.webContents.on('render-process-gone', (_event, details) => {
    appendLog(`[Renderer process gone] reason=${details.reason} exitCode=${details.exitCode}`);
  });

  // 立即显示启动等待画面，避免用户等待后端启动期间看到空白屏幕
  await mainWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(buildLoadingHtml())}`);

  const backendReady = await ensureBackendStarted();
  if (!backendReady) {
    const errHtml = buildErrorHtml(
      'BiliTune 本地后端服务启动失败',
      `请检查 Python 虚拟环境（backend/.venv）或本地端口 ${activeBackendPort} 是否异常。`,
    );
    await mainWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(errHtml)}`);
    return;
  }

  let targetUrl = `${activeBackendUrl}/`;
  if (isDev) {
    const devCandidate = (process.env.VITE_DEV_SERVER_URL || 'http://127.0.0.1:5173').trim();
    if (await checkHttpReachable(devCandidate)) {
      targetUrl = devCandidate;
    } else {
      appendLog(`Vite dev server ${devCandidate} not reachable, falling back to ${targetUrl}`);
    }
  }
  appendLog(`Loading UI URL: ${targetUrl}`);
  try {
    await mainWindow.webContents.session.clearCache();
  } catch {
    // ignore cache clear error
  }
  await mainWindow.loadURL(targetUrl);
  startClipboardWatcher();
}

ipcMain.on('desktop:get-config', (event) => {
  event.returnValue = {
    backendBaseUrl: activeBackendUrl,
    authToken: BACKEND_AUTH_TOKEN,
  };
});

ipcMain.handle('clipboard:setEnabled', async (_event, enabled) => {
  clipboardWatchEnabled = Boolean(enabled);
  if (clipboardWatchEnabled) {
    startClipboardWatcher();
  } else {
    stopClipboardWatcher();
  }
  return clipboardWatchEnabled;
});

ipcMain.handle('dialog:selectDirectory', async (_event, defaultPath) => {
  const result = await dialog.showOpenDialog(mainWindow, {
    defaultPath: defaultPath || undefined,
    properties: ['openDirectory', 'createDirectory'],
  });
  if (result.canceled || !result.filePaths.length) {
    return null;
  }
  return result.filePaths[0];
});

ipcMain.handle('dialog:selectAudioFile', async (_event, defaultPath) => {
  const result = await dialog.showOpenDialog(mainWindow, {
    title: '定位已入库的音频文件新位置',
    defaultPath: defaultPath || undefined,
    properties: ['openFile'],
    filters: [
      { name: '音频文件', extensions: ['m4a', 'mp3', 'flac', 'opus', 'ogg', 'mp4'] },
      { name: '所有文件', extensions: ['*'] },
    ],
  });
  if (result.canceled || !result.filePaths.length) {
    return null;
  }
  return result.filePaths[0];
});

ipcMain.handle('shell:showItemInFolder', async (_event, targetPath) => {
  if (targetPath && fs.existsSync(targetPath)) {
    shell.showItemInFolder(targetPath);
    return true;
  }
  return false;
});

ipcMain.handle('shell:openExternal', async (_event, url) => {
  if (url && /^https?:\/\//i.test(url)) {
    await shell.openExternal(url);
    return true;
  }
  return false;
});

app.commandLine.appendSwitch('proxy-bypass-list', '127.0.0.1,localhost,<local>');
app.whenReady().then(createWindow);

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    createWindow();
  }
});

app.on('window-all-closed', () => {
  stopClipboardWatcher();
  if (process.platform !== 'darwin') {
    stopBackend();
    app.quit();
  }
});

app.on('before-quit', () => {
  stopClipboardWatcher();
  stopBackend();
});
