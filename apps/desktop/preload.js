const { contextBridge, ipcRenderer } = require('electron');

const apiArg = process.argv.find((item) => item.startsWith('--paper-tool-api-base='));
const apiBaseUrl = apiArg ? apiArg.replace('--paper-tool-api-base=', '') : 'http://127.0.0.1:8000';

contextBridge.exposeInMainWorld('__PAPER_TOOL_API_BASE_URL__', apiBaseUrl);
contextBridge.exposeInMainWorld('paperToolDesktop', {
  apiBaseUrl,
  onStartupError(callback) {
    ipcRenderer.on('paper-tool-startup-error', (_event, message) => callback(message));
  }
});
