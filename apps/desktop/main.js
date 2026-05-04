const { app, BrowserWindow, dialog } = require('electron');
const path = require('path');
const fs = require('fs');
const http = require('http');
const { spawn } = require('child_process');

const PRODUCT_DIR_NAME = 'PaperTool';
const BACKEND_PORT = Number(process.env.PAPER_TOOL_BACKEND_PORT || '8000');
const BACKEND_URL = `http://127.0.0.1:${BACKEND_PORT}`;

let mainWindow = null;
let backendProcess = null;

function appDataDir() {
  return path.join(app.getPath('appData'), PRODUCT_DIR_NAME);
}

function resourcePath(...parts) {
  if (app.isPackaged) {
    return path.join(process.resourcesPath, 'resources', ...parts);
  }
  return path.join(__dirname, 'resources', ...parts);
}

function ensureUserData() {
  const root = appDataDir();
  for (const child of ['', 'papers', 'audio', 'cache', 'models']) {
    fs.mkdirSync(path.join(root, child), { recursive: true });
  }
  const configFile = path.join(root, 'config.json');
  if (!fs.existsSync(configFile)) {
    const template = {
      data_dir: root,
      paper_dir: path.join(root, 'papers'),
      audio_dir: path.join(root, 'audio'),
      cache_dir: path.join(root, 'cache'),
      models_dir: path.join(root, 'models'),
      db_path: path.join(root, 'app.db'),
      speech_model_size: 'tiny.en',
      related_papers_enable_network: false,
      scholarly_search_enable_network: false,
      unpaywall_email: ''
    };
    fs.writeFileSync(configFile, `${JSON.stringify(template, null, 2)}\n`, 'utf8');
  }
  return { root, configFile };
}

function backendExecutablePath() {
  const exeName = process.platform === 'win32' ? 'paper-tool-backend.exe' : 'paper-tool-backend';
  return resourcePath('backend', exeName);
}

function startBackend(runtime) {
  const executable = backendExecutablePath();
  if (!fs.existsSync(executable)) {
    throw new Error(`Backend executable not found: ${executable}`);
  }

  backendProcess = spawn(executable, [], {
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
    env: {
      PATH: process.env.PATH || '',
      SYSTEMROOT: process.env.SYSTEMROOT || process.env.SystemRoot || '',
      SystemRoot: process.env.SystemRoot || process.env.SYSTEMROOT || '',
      APPDATA: process.env.APPDATA || app.getPath('appData'),
      PAPER_TOOL_DATA_DIR: runtime.root,
      PAPER_TOOL_CONFIG_FILE: runtime.configFile,
      PAPER_TOOL_BACKEND_PORT: String(BACKEND_PORT)
    }
  });

  backendProcess.stdout.on('data', (chunk) => {
    const message = chunk.toString('utf8').replace(/Bearer\s+\S+/gi, 'Bearer [redacted]').trim();
    if (message) {
      console.log(`[backend] ${message}`);
    }
  });
  backendProcess.stderr.on('data', (chunk) => {
    const message = chunk.toString('utf8').replace(/Bearer\s+\S+/gi, 'Bearer [redacted]').trim();
    if (message) {
      console.error(`[backend] ${message}`);
    }
  });
  backendProcess.on('exit', (code, signal) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('paper-tool-startup-error', `Backend exited: ${code ?? signal ?? 'unknown'}`);
    }
  });
}

function healthCheck() {
  return new Promise((resolve, reject) => {
    const request = http.get(`${BACKEND_URL}/health`, { timeout: 1000 }, (response) => {
      response.resume();
      if (response.statusCode === 200) {
        resolve();
        return;
      }
      reject(new Error(`Backend health returned ${response.statusCode}`));
    });
    request.on('timeout', () => {
      request.destroy(new Error('Backend health timed out'));
    });
    request.on('error', reject);
  });
}

async function waitForBackend() {
  const started = Date.now();
  let lastError = null;
  while (Date.now() - started < 30000) {
    try {
      await healthCheck();
      return;
    } catch (error) {
      lastError = error;
      await new Promise((resolve) => setTimeout(resolve, 500));
    }
  }
  throw lastError || new Error('Backend did not become healthy');
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1320,
    height: 860,
    minWidth: 980,
    minHeight: 680,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      additionalArguments: [`--paper-tool-api-base=${BACKEND_URL}`]
    }
  });

  const indexPath = resourcePath('web', 'index.html');
  mainWindow.loadFile(indexPath);
}

async function boot() {
  const runtime = ensureUserData();
  createWindow();
  try {
    startBackend(runtime);
    await waitForBackend();
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.loadFile(path.join(__dirname, 'startup-error.html'), {
        query: { message }
      });
    } else {
      dialog.showErrorBox('PaperTool startup failed', message);
    }
  }
}

app.whenReady().then(boot);

app.on('window-all-closed', () => {
  app.quit();
});

app.on('before-quit', () => {
  if (backendProcess && !backendProcess.killed) {
    backendProcess.kill();
  }
});
