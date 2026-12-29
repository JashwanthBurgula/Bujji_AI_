'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('bujjiApproval', {
  onRequest: (cb) => {
    ipcRenderer.on('approval-request', (_event, payload) => cb(payload));
  },
  decide: (approvalId, actionHash, decision) => {
    ipcRenderer.send('approval-decision', {
      type: 'approval.decision',
      approval_id: String(approvalId || ''),
      action_hash: String(actionHash || ''),
      decision: decision === 'approve' ? 'approve' : 'deny',
      method: 'orb_click',
    });
  },
  killAll: () => {
    ipcRenderer.send('approval-kill', { type: 'task.kill', reason: 'orb_kill_button' });
  },
});
