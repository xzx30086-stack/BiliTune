const { contextBridge, ipcRenderer } = require('electron');

function readDesktopConfig() {
  try {
    const cfg = ipcRenderer.sendSync('desktop:get-config');
    if (cfg && typeof cfg === 'object') {
      return {
        backendBaseUrl: cfg.backendBaseUrl || `http://127.0.0.1:${process.env.BILITUNE_PORT || '18765'}`,
        authToken: cfg.authToken || '',
      };
    }
  } catch {
    // fallback for older environments
  }
  return {
    backendBaseUrl: `http://127.0.0.1:${process.env.BILITUNE_PORT || '18765'}`,
    authToken: '',
  };
}

const desktopConfig = readDesktopConfig();

contextBridge.exposeInMainWorld('bilituneDesktop', {
  backendBaseUrl: desktopConfig.backendBaseUrl,
  authToken: desktopConfig.authToken,
  selectDirectory: (defaultPath) => ipcRenderer.invoke('dialog:selectDirectory', defaultPath),
  selectAudioFile: (defaultPath) => ipcRenderer.invoke('dialog:selectAudioFile', defaultPath),
  showItemInFolder: (targetPath) => ipcRenderer.invoke('shell:showItemInFolder', targetPath),
  openExternal: (url) => ipcRenderer.invoke('shell:openExternal', url),
  setClipboardWatchEnabled: (enabled) => ipcRenderer.invoke('clipboard:setEnabled', Boolean(enabled)),
  onClipboardLink: (callback) => {
    if (typeof callback !== 'function') {
      return () => {};
    }
    const listener = (_event, text) => callback(text);
    ipcRenderer.on('clipboard:bili-link', listener);
    return () => {
      ipcRenderer.removeListener('clipboard:bili-link', listener);
    };
  },
});
