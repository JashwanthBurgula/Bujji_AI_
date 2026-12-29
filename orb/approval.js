'use strict';

// Strictly textContent-only rendering: untrusted targets/summaries can never execute HTML or scripts.
let currentApprovalId = '';
let currentActionHash = '';
let expiresAtMs = 0;
let tickTimer = null;

const badgeEl = document.getElementById('risk-badge');
const ttlEl = document.getElementById('ttl-label');
const summaryEl = document.getElementById('summary-text');
const metaEl = document.getElementById('meta-text');
const warnEl = document.getElementById('prov-warn');
const approveBtn = document.getElementById('btn-approve');
const denyBtn = document.getElementById('btn-deny');
const killBtn = document.getElementById('btn-kill');

function updateCountdown() {
  if (!expiresAtMs) return;
  const left = Math.max(0, Math.ceil((expiresAtMs - Date.now()) / 1000));
  ttlEl.textContent = `${left}s`;
  if (left <= 0) {
    approveBtn.disabled = true;
    summaryEl.textContent = 'Approval expired. Action cancelled.';
    if (tickTimer) {
      clearInterval(tickTimer);
      tickTimer = null;
    }
  }
}

window.bujjiApproval.onRequest((req) => {
  if (!req || typeof req !== 'object') return;
  currentApprovalId = String(req.approval_id || '');
  currentActionHash = String(req.action_hash || '');
  approveBtn.disabled = false;

  badgeEl.textContent = String(req.risk || 'HIGH_IMPACT');
  summaryEl.textContent = String(req.summary || 'Confirm action');
  const shortHash = currentActionHash ? currentActionHash.slice(0, 10) : '';
  metaEl.textContent = `Tool: ${String(req.tool || '')} | Target: ${String(req.target || '(none)')} | #${shortHash}`;

  const warning = String(req.provenance_warning || '').trim();
  if (warning) {
    warnEl.textContent = warning;
    warnEl.classList.add('visible');
  } else {
    warnEl.textContent = '';
    warnEl.classList.remove('visible');
  }

  expiresAtMs = req.expires_at ? Date.parse(req.expires_at) : Date.now() + 60000;
  if (tickTimer) clearInterval(tickTimer);
  updateCountdown();
  tickTimer = setInterval(updateCountdown, 500);
});

approveBtn.addEventListener('click', () => {
  if (!currentApprovalId || !currentActionHash) return;
  window.bujjiApproval.decide(currentApprovalId, currentActionHash, 'approve');
});

denyBtn.addEventListener('click', () => {
  if (!currentApprovalId || !currentActionHash) return;
  window.bujjiApproval.decide(currentApprovalId, currentActionHash, 'deny');
});

killBtn.addEventListener('click', () => {
  window.bujjiApproval.killAll();
});
