const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('bilituneDesktop', {
  backendBaseUrl: `http://127.0.0.1:${process.env.BILITUNE_PORT || '18765'}`,
  selectDirectory: (defaultPath) => ipcRenderer.invoke('dialog:selectDirectory', defaultPath),
  selectAudioFile: (defaultPath) => ipcRenderer.invoke('dialog:selectAudioFile', defaultPath),
  showItemInFolder: (targetPath) => ipcRenderer.invoke('shell:showItemInFolder', targetPath),
  openExternal: (url) => ipcRenderer.invoke('shell:openExternal', url),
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
