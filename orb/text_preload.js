'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('bujjiTextInput', {
  submit: (text) => {
    const clean = String(text || '').trim();
    if (!clean || clean.length > 500) return false;
    ipcRenderer.send('orb-text-submit', {
      type: 'text.submit',
      text: clean,
    });
    return true;
  },
  hide: () => {
    ipcRenderer.send('orb-text-hide');
  },
  onFocus: (cb) => {
    ipcRenderer.on('orb-text-focus', () => cb());
  },
});
