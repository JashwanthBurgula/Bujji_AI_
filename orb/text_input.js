'use strict';

const inputEl = document.getElementById('cmd-input');
const sendBtn = document.getElementById('send-btn');

function submitCurrent() {
  const val = String(inputEl.value || '').trim();
  if (!val) return;
  if (window.bujjiTextInput.submit(val)) {
    inputEl.value = '';
    window.bujjiTextInput.hide();
  }
}

sendBtn.addEventListener('click', submitCurrent);

inputEl.addEventListener('keydown', (ev) => {
  if (ev.key === 'Enter') {
    ev.preventDefault();
    submitCurrent();
  } else if (ev.key === 'Escape') {
    ev.preventDefault();
    window.bujjiTextInput.hide();
  }
});

window.bujjiTextInput.onFocus(() => {
  inputEl.focus();
  inputEl.select();
});
