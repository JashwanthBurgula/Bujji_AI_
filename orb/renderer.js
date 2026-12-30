/**
 * orb/renderer.js -- High-Performance Canvas Renderer for Bujji Face Orb.
 *
 * Performance Architecture:
 *   - Pre-renders mandala geometry and HUD compass ticks to an offscreen bitmap ONCE.
 *   - Zero shadowBlur per frame; uses multi-pass additive ('lighter') strokes for neon glow.
 *   - Capped ember particle system (32 particles).
 *   - Asymmetric low-pass level filter (fast attack, smooth release).
 *   - IDLE = ZERO WORK: Stops requestAnimationFrame and calls win.hide() when idle.
 *   - WebSocket auto-reconnect with exponential backoff (1s -> 2s -> 4s -> max 5s).
 *   - Standalone demo mode (?demo=1) for offline tuning.
 */

const { ipcRenderer } = (typeof window !== 'undefined' && window.require)
  ? window.require('electron')
  : { ipcRenderer: null };

const SIZE = 360; // Logical drawing space (mandala geometry stays untouched)
const DISPLAY_SIZE = 180; // Compact corner window size
const CENTER = SIZE / 2;
const SCALE_FACTOR = DISPLAY_SIZE / SIZE;
const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
const TARGET_FRAME_MS = 1000 / 30; // 30 FPS smooth pacing to keep GPU < 3%

const canvas = document.getElementById('orbCanvas');
canvas.width = Math.round(DISPLAY_SIZE * dpr);
canvas.height = Math.round(DISPLAY_SIZE * dpr);
canvas.style.width = `${DISPLAY_SIZE}px`;
canvas.style.height = `${DISPLAY_SIZE}px`;

const ctx = canvas.getContext('2d', { alpha: true });
ctx.scale(dpr * SCALE_FACTOR, dpr * SCALE_FACTOR);

// State tracking
let currentState = 'idle';
let targetLevel = 0.0;
let smoothedLevel = 0.0;
let stateAlpha = 0.0; // 0.0 = fully transparent, 1.0 = fully active
let isRendering = false;
let rafId = null;
let lastFrameTime = performance.now();
let lastDrawTime = performance.now();
let globalTime = 0;

// Color Palette (Matched to Bujji Face Reference)
const COLORS = {
  amber:   { r: 255, g: 148, b: 64  }, // Flame Amber / Peach Gold
  magenta: { r: 228, g: 72,  b: 245 }, // Luminous Rose / Magenta
  violet:  { r: 126, g: 94,  b: 255 }, // Royal Violet / Indigo
  cyan:    { r: 77,  g: 238, b: 234 }, // Central Oscilloscope Cyan
  gold:    { r: 255, g: 195, b: 77  }, // Sacred Mandala Gold
};

// ── 1. PRE-RENDER MANDALA & HUD TICKS TO OFFSCREEN BITMAP ───────────────────
const offscreenCanvas = document.createElement('canvas');
offscreenCanvas.width = Math.round(SIZE * dpr);
offscreenCanvas.height = Math.round(SIZE * dpr);
const offCtx = offscreenCanvas.getContext('2d', { alpha: true });
offCtx.scale(dpr, dpr);

function preRenderMandala() {
  offCtx.clearRect(0, 0, SIZE, SIZE);
  offCtx.save();
  offCtx.translate(CENTER, CENTER);

  // 0. Soft Ambient Circular Halo Backdrop (0% per-frame cost)
  const haloGrad = offCtx.createRadialGradient(0, 0, 50, 0, 0, 162);
  haloGrad.addColorStop(0.0, 'rgba(12, 10, 24, 0.36)');
  haloGrad.addColorStop(0.55, 'rgba(28, 16, 42, 0.28)');
  haloGrad.addColorStop(0.78, 'rgba(255, 140, 56, 0.14)');
  haloGrad.addColorStop(0.92, 'rgba(122, 92, 255, 0.08)');
  haloGrad.addColorStop(1.0, 'rgba(0, 0, 0, 0.0)');
  offCtx.fillStyle = haloGrad;
  offCtx.beginPath();
  offCtx.arc(0, 0, 162, 0, Math.PI * 2);
  offCtx.fill();

  // A. Outer Concentric Halo Rings
  const outerR = 148;
  const midR   = 130;
  const innerR = 116;

  // Soft outer rim ring
  offCtx.lineWidth = 1.0;
  offCtx.strokeStyle = 'rgba(255, 195, 77, 0.22)';
  offCtx.beginPath();
  offCtx.arc(0, 0, outerR, 0, Math.PI * 2);
  offCtx.stroke();

  // Primary mandala base ring
  offCtx.lineWidth = 1.2;
  offCtx.strokeStyle = 'rgba(255, 195, 77, 0.45)';
  offCtx.beginPath();
  offCtx.arc(0, 0, midR, 0, Math.PI * 2);
  offCtx.stroke();

  // B. Sacred Geometry Mandala Petals (16 Petals with Nested Contours & Spine)
  const numPetals = 16;
  for (let i = 0; i < numPetals; i++) {
    const angle = (i * Math.PI * 2) / numPetals;
    const nextAngle = ((i + 1) * Math.PI * 2) / numPetals;
    const midAngle = (angle + nextAngle) / 2;

    // Outer Petal Contour
    const x1 = Math.cos(angle) * midR;
    const y1 = Math.sin(angle) * midR;
    const x2 = Math.cos(midAngle) * outerR;
    const y2 = Math.sin(midAngle) * outerR;
    const x3 = Math.cos(nextAngle) * midR;
    const y3 = Math.sin(nextAngle) * midR;

    offCtx.strokeStyle = 'rgba(255, 195, 77, 0.42)';
    offCtx.lineWidth = 1.05;
    offCtx.beginPath();
    offCtx.moveTo(x1, y1);
    offCtx.quadraticCurveTo(x2 * 1.02, y2 * 1.02, x2, y2);
    offCtx.quadraticCurveTo(x2 * 0.98, y2 * 0.98, x3, y3);
    offCtx.stroke();

    // Nested Inner Petal Contour
    const inMidR = midR * 1.025;
    const inOuterR = outerR * 0.945;
    const ix1 = Math.cos(angle + 0.04) * inMidR;
    const iy1 = Math.sin(angle + 0.04) * inMidR;
    const ix2 = Math.cos(midAngle) * inOuterR;
    const iy2 = Math.sin(midAngle) * inOuterR;
    const ix3 = Math.cos(nextAngle - 0.04) * inMidR;
    const iy3 = Math.sin(nextAngle - 0.04) * inMidR;

    offCtx.strokeStyle = 'rgba(255, 215, 120, 0.25)';
    offCtx.lineWidth = 0.8;
    offCtx.beginPath();
    offCtx.moveTo(ix1, iy1);
    offCtx.quadraticCurveTo(ix2 * 1.015, iy2 * 1.015, ix2, iy2);
    offCtx.quadraticCurveTo(ix2 * 0.985, iy2 * 0.985, ix3, iy3);
    offCtx.stroke();

    // Petal Center Spine
    offCtx.strokeStyle = 'rgba(255, 215, 120, 0.28)';
    offCtx.beginPath();
    offCtx.moveTo(Math.cos(midAngle) * midR, Math.sin(midAngle) * midR);
    offCtx.lineTo(ix2, iy2);
    offCtx.stroke();
  }

  // C. Stardust Bead Ring along base
  const numBeads = 64;
  offCtx.fillStyle = 'rgba(255, 220, 145, 0.42)';
  offCtx.beginPath();
  for (let b = 0; b < numBeads; b++) {
    const ba = (b * Math.PI * 2) / numBeads;
    const br = midR - 2.0 + ((b % 2 === 0) ? 1.2 : -1.2);
    const bx = Math.cos(ba) * br;
    const by = Math.sin(ba) * br;
    offCtx.moveTo(bx + 0.9, by);
    offCtx.arc(bx, by, 0.9, 0, Math.PI * 2);
  }
  offCtx.fill();

  // D. Inner Stardust Halo Track
  offCtx.strokeStyle = 'rgba(255, 215, 120, 0.26)';
  offCtx.lineWidth = 1.0;
  offCtx.beginPath();
  offCtx.arc(0, 0, innerR, 0, Math.PI * 2);
  offCtx.stroke();

  // E. Technical HUD Reticle (Concentric Gauge & Compass Ticks)
  const hudR = 60;
  offCtx.strokeStyle = 'rgba(77, 238, 234, 0.28)';
  offCtx.lineWidth = 0.9;
  offCtx.beginPath();
  offCtx.arc(0, 0, hudR, 0, Math.PI * 2);
  offCtx.stroke();

  // Dashed inner circle
  offCtx.save();
  offCtx.setLineDash([2, 5]);
  offCtx.strokeStyle = 'rgba(77, 238, 234, 0.20)';
  offCtx.beginPath();
  offCtx.arc(0, 0, hudR - 11, 0, Math.PI * 2);
  offCtx.stroke();
  offCtx.restore();

  // Radial Compass Ticks (Batched)
  const numTicks = 36;
  offCtx.strokeStyle = 'rgba(77, 238, 234, 0.36)';
  offCtx.lineWidth = 1.0;
  offCtx.beginPath();
  for (let i = 0; i < numTicks; i++) {
    const a = (i * Math.PI * 2) / numTicks;
    const isMajor = (i % 9 === 0);
    const tickLen = isMajor ? 8 : 3.5;
    const r1 = hudR - tickLen;
    const r2 = hudR;
    offCtx.moveTo(Math.cos(a) * r1, Math.sin(a) * r1);
    offCtx.lineTo(Math.cos(a) * r2, Math.sin(a) * r2);
  }
  offCtx.stroke();

  offCtx.restore();
}
preRenderMandala();

// ── 2. PARTICLES SYSTEM (Capped at 24 Embers, Batched Draw Calls) ─────────────
const MAX_PARTICLES = 24;
const particles = [];
for (let i = 0; i < MAX_PARTICLES; i++) {
  particles.push({
    angle: Math.random() * Math.PI * 2,
    radius: 112 + Math.random() * 34,
    angularSpeed: (Math.random() - 0.5) * 0.012,
    radialSpeed: (Math.random() - 0.5) * 0.18,
    size: 1.0 + Math.random() * 1.4,
    baseAlpha: 0.30 + Math.random() * 0.60,
    pulseSpeed: 1.4 + Math.random() * 2.0,
    bucket: i % 2,
  });
}

function updateAndDrawParticles(alpha) {
  ctx.save();
  ctx.translate(CENTER, CENTER);

  for (let b = 0; b < 2; b++) {
    const pulse = b === 0
      ? (0.55 + 0.35 * Math.sin(globalTime * 2.1))
      : (0.55 + 0.35 * Math.cos(globalTime * 1.7));
    ctx.fillStyle = `rgba(255, 215, 140, ${(alpha * pulse).toFixed(3)})`;
    ctx.beginPath();
    for (let i = 0; i < particles.length; i++) {
      const p = particles[i];
      if (p.bucket !== b) continue;
      p.angle += p.angularSpeed;
      p.radius += p.radialSpeed;
      if (p.radius < 110 || p.radius > 146) p.radialSpeed *= -1;

      const x = Math.cos(p.angle) * p.radius;
      const y = Math.sin(p.angle) * p.radius;
      ctx.moveTo(x + p.size, y);
      ctx.arc(x, y, p.size, 0, Math.PI * 2);
    }
    ctx.fill();
  }

  ctx.restore();
}

// ── 3. FLUID ENERGY RIBBONS (Braided Silk Torus with Additive Glow) ────────
function drawRibbonBundle(color, baseR, amp, harmonicK, rotSpeed, phaseOffset, alpha) {
  const strands = [
    { dr: -1.6, dPhase: -0.22, aMul: 0.60, width: 1.0 },
    { dr:  0.0, dPhase:  0.00, aMul: 1.00, width: 1.7 },
    { dr:  1.6, dPhase:  0.22, aMul: 0.60, width: 1.0 },
  ];
  const points = 48;
  const baseRot = globalTime * rotSpeed + phaseOffset;

  // 1. Wide Soft Atmospheric Aura Pass (replaces expensive shadowBlur)
  ctx.beginPath();
  for (let i = 0; i <= points; i++) {
    const theta = (i * Math.PI * 2) / points;
    const wave = Math.sin(theta * harmonicK + baseRot) * amp
               + Math.cos(theta * 2.0 - baseRot * 0.65) * (amp * 0.45);
    const r = baseR + wave;
    const x = CENTER + Math.cos(theta) * r;
    const y = CENTER + Math.sin(theta) * r;
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.closePath();
  ctx.lineWidth = 11.0;
  ctx.strokeStyle = `rgba(${color.r}, ${color.g}, ${color.b}, ${(0.14 * alpha).toFixed(3)})`;
  ctx.stroke();

  ctx.lineWidth = 5.0;
  ctx.strokeStyle = `rgba(${color.r}, ${color.g}, ${color.b}, ${(0.28 * alpha).toFixed(3)})`;
  ctx.stroke();

  // 2. Braided Silk Filament Strands
  for (let s = 0; s < strands.length; s++) {
    const st = strands[s];
    const rot = baseRot + st.dPhase;
    ctx.beginPath();
    for (let i = 0; i <= points; i++) {
      const theta = (i * Math.PI * 2) / points;
      const wave = Math.sin(theta * harmonicK + rot) * amp
                 + Math.cos(theta * 2.0 - rot * 0.65) * (amp * 0.45);
      const r = baseR + st.dr + wave;
      const x = CENTER + Math.cos(theta) * r;
      const y = CENTER + Math.sin(theta) * r;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.closePath();
    ctx.lineWidth = st.width;
    ctx.strokeStyle = `rgba(${color.r}, ${color.g}, ${color.b}, ${(0.78 * alpha * st.aMul).toFixed(3)})`;
    ctx.stroke();
  }
}

// ── 4. CENTRAL OSCILLOSCOPE WAVEFORM & SPECTRUM HUD (Batched Strokes) ──────
function drawCenterWaveform(alpha, level) {
  const waveW = 108;
  const startX = CENTER - waveW / 2;
  const endX   = CENTER + waveW / 2;
  const steps  = 40;

  const waveAmp = (currentState === 'thinking')
    ? 2.2 + 3.5 * Math.sin(globalTime * 3.5)
    : (1.5 + level * 20.0);

  // A. Horizontal Glowing Baseline Beam
  ctx.beginPath();
  ctx.moveTo(startX, CENTER);
  ctx.lineTo(endX, CENTER);
  ctx.lineWidth = 1.0;
  ctx.strokeStyle = `rgba(${COLORS.cyan.r}, ${COLORS.cyan.g}, ${COLORS.cyan.b}, ${(0.45 * alpha).toFixed(3)})`;
  ctx.stroke();

  // B. Vertical Audio Spectrum Needles (Single Batched Path)
  const numBars = 28;
  ctx.beginPath();
  for (let b = 0; b <= numBars; b++) {
    const bx = startX + (b * waveW) / numBars;
    const norm = (b / numBars) * 2 - 1;
    const windowEnv = Math.cos((norm * Math.PI) / 2);
    const needleHeight = (waveAmp * 0.85 * windowEnv)
      * (0.35 + 0.65 * Math.abs(Math.sin(b * 1.8 + globalTime * 11.0)));

    if (needleHeight > 0.8) {
      ctx.moveTo(bx, CENTER - needleHeight);
      ctx.lineTo(bx, CENTER + needleHeight);
    }
  }
  ctx.lineWidth = 1.1;
  ctx.strokeStyle = `rgba(${COLORS.cyan.r}, ${COLORS.cyan.g}, ${COLORS.cyan.b}, ${(0.55 * alpha).toFixed(3)})`;
  ctx.stroke();

  // C. Dynamic Sine Waveform Curve
  ctx.beginPath();
  ctx.moveTo(startX, CENTER);

  for (let i = 0; i <= steps; i++) {
    const x = startX + (i * waveW) / steps;
    const progress = (i / steps) * 2 - 1;
    const windowEnv = Math.cos((progress * Math.PI) / 2);

    const freq = (currentState === 'speaking') ? 13.0 : 8.0;
    const yOffset = Math.sin(progress * freq + globalTime * 8.0)
                  * Math.cos(progress * 3.5 - globalTime * 4.0)
                  * waveAmp
                  * windowEnv;

    ctx.lineTo(x, CENTER + yOffset);
  }

  // Faint cyan outer glow pass
  ctx.lineWidth = 4.2;
  ctx.strokeStyle = `rgba(${COLORS.cyan.r}, ${COLORS.cyan.g}, ${COLORS.cyan.b}, ${(0.22 * alpha).toFixed(3)})`;
  ctx.stroke();

  // Cyan core stroke
  ctx.lineWidth = 1.6;
  ctx.strokeStyle = `rgba(${COLORS.cyan.r}, ${COLORS.cyan.g}, ${COLORS.cyan.b}, ${(0.92 * alpha).toFixed(3)})`;
  ctx.stroke();
}

// ── 5. MAIN ANIMATION LOOP (30 FPS Paced, Zero-Work Idle) ──────────────────
function renderLoop(now) {
  if ((now - lastDrawTime) < TARGET_FRAME_MS) {
    rafId = requestAnimationFrame(renderLoop);
    return;
  }
  lastDrawTime = now;

  const dt = Math.min((now - lastFrameTime) / 1000, 0.1);
  lastFrameTime = now;
  globalTime += dt;

  // A. Asymmetric Low-Pass Level Filter (Fast Attack, Smooth Release)
  const attack = 0.45;
  const release = 0.12;
  const k = (targetLevel > smoothedLevel) ? attack : release;
  smoothedLevel += (targetLevel - smoothedLevel) * k;

  // B. State Transition Fade (350ms fade to/from idle)
  const fadeSpeed = dt / 0.35;
  if (currentState === 'idle') {
    stateAlpha = Math.max(0.0, stateAlpha - fadeSpeed);
  } else {
    stateAlpha = Math.min(1.0, stateAlpha + fadeSpeed);
  }

  // C. IDLE = ZERO WORK CHECK
  if (currentState === 'idle' && stateAlpha <= 0.001) {
    stateAlpha = 0.0;
    ctx.clearRect(0, 0, SIZE, SIZE);
    isRendering = false;
    if (ipcRenderer) {
      ipcRenderer.send('orb-hide');
    }
    cancelAnimationFrame(rafId);
    rafId = null;
    return; // Complete halt
  }

  // Clear Canvas for next frame
  ctx.clearRect(0, 0, SIZE, SIZE);

  // 1. Draw Pre-rendered Sacred Mandala (DPI-corrected explicit SIZE x SIZE)
  const mandalaAngle = globalTime * 0.035;
  ctx.save();
  ctx.globalAlpha = stateAlpha;
  ctx.translate(CENTER, CENTER);
  ctx.rotate(mandalaAngle);
  ctx.drawImage(offscreenCanvas, -CENTER, -CENTER, SIZE, SIZE);
  ctx.restore();

  // 2. Draw Floating Ember Particles (Batched)
  updateAndDrawParticles(stateAlpha);

  // 3. Draw 3 Flowing Energy Ribbons with Additive Blending
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';

  // Smooth circular torus harmonics per state
  let baseAmp = 5.5;
  let amberSpeed = 0.65;
  let magentaSpeed = -0.55;
  let violetSpeed = 0.45;

  if (currentState === 'listening') {
    baseAmp = 5.0 + smoothedLevel * 10.5;
  } else if (currentState === 'thinking') {
    baseAmp = 6.5 + 2.5 * Math.sin(globalTime * 2.5);
    amberSpeed = 1.15;
    magentaSpeed = -0.95;
    violetSpeed = 0.85;
  } else if (currentState === 'acting') {
    baseAmp = 8.0 + 3.0 * Math.abs(Math.sin(globalTime * 3.4));
    amberSpeed = 1.75;
    magentaSpeed = -1.45;
    violetSpeed = 1.30;
  } else if (currentState === 'speaking') {
    baseAmp = 7.5 + smoothedLevel * 13.5;
    amberSpeed = 1.40;
    magentaSpeed = -1.20;
    violetSpeed = 1.10;
  } else if (currentState === 'error') {
    baseAmp = 9.0 + 4.0 * Math.abs(Math.sin(globalTime * 6.0));
    amberSpeed = 0.25;
    magentaSpeed = -0.25;
    violetSpeed = 0.25;
  }

  // Ribbon 1: Flame Amber (switches to red in error state)
  const r1 = currentState === 'error' ? { r: 255, g: 77, b: 79 } : COLORS.amber;
  drawRibbonBundle(r1, 90, baseAmp, 2.0, amberSpeed, 0.0, stateAlpha);
  // Ribbon 2: Luminous Magenta
  drawRibbonBundle(COLORS.magenta, 87, baseAmp * 0.88, 3.0, magentaSpeed, 2.1, stateAlpha);
  // Ribbon 3: Royal Violet
  drawRibbonBundle(COLORS.violet, 94, baseAmp * 1.05, 2.0, violetSpeed, 4.2, stateAlpha);

  // 4. Central Audio Waveform
  drawCenterWaveform(stateAlpha, smoothedLevel);

  ctx.restore();

  // Request next frame
  rafId = requestAnimationFrame(renderLoop);
}

function ensureRenderLoop() {
  if (!isRendering) {
    isRendering = true;
    const now = performance.now();
    lastFrameTime = now;
    lastDrawTime = now - TARGET_FRAME_MS; // Render first frame immediately
    if (ipcRenderer) {
      ipcRenderer.send('orb-show');
    }
    rafId = requestAnimationFrame(renderLoop);
  }
}

// ── 6. STATE TRANSITION DISPATCHER ─────────────────────────────────────────
let lastReportedState = 'idle';
let previewTimer = null;

if (ipcRenderer) {
  window.addEventListener('error', (event) => {
    try {
      ipcRenderer.send('orb-renderer-log', {
        level: 'ERROR',
        message: `window.error: ${event.message || 'unknown'} (${event.filename || ''}:${event.lineno || 0})`,
      });
    } catch (_) {}
  });
  window.addEventListener('unhandledrejection', (event) => {
    try {
      const reason = event && event.reason ? String(event.reason) : 'unknown rejection';
      ipcRenderer.send('orb-renderer-log', {
        level: 'ERROR',
        message: `unhandledrejection: ${reason}`,
      });
    } catch (_) {}
  });
}

const stateBadge = document.getElementById('stateBadge');
const STATE_LABELS = {
  idle: '',
  listening: 'Listening',
  thinking: 'Thinking',
  acting: 'Working',
  speaking: 'Speaking',
  error: 'Error',
};

function updateStateBadge(state) {
  if (!stateBadge) return;
  const label = STATE_LABELS[state] || '';
  stateBadge.textContent = label;
  stateBadge.className = label ? `visible state-${state}` : '';
}

function setOrbState(state, level = 0.0) {
  currentState = state;
  targetLevel = Math.max(0.0, Math.min(1.0, level));
  updateStateBadge(state);

  if (ipcRenderer && state !== lastReportedState) {
    lastReportedState = state;
    ipcRenderer.send('orb-state', state);
  }

  if (currentState !== 'idle' || stateAlpha > 0.0) {
    ensureRenderLoop();
    if (ipcRenderer && currentState !== 'idle') {
      ipcRenderer.send('orb-show');
    }
  }
}

if (ipcRenderer) {
  ipcRenderer.on('orb-preview', () => {
    if (previewTimer) {
      clearTimeout(previewTimer);
      previewTimer = null;
    }
    setOrbState('listening', 0.45);
    previewTimer = setTimeout(() => {
      previewTimer = null;
      setOrbState('idle', 0.0);
    }, 4000);
  });
}

// ── 7. WEBSOCKET CONNECTION WITH RECONNECT BACKOFF ─────────────────────────
const WS_URL = (() => {
  try {
    const params = new URLSearchParams(window.location.search || '');
    const tok = params.get('token');
    if (tok) return `ws://127.0.0.1:8765/?token=${encodeURIComponent(tok)}`;
  } catch (_) {}
  return 'ws://127.0.0.1:8765';
})();
let reconnectDelay = 1000;
let ws = null;

if (ipcRenderer) {
  ipcRenderer.on('ws-send-json', (_event, payload) => {
    if (ws && ws.readyState === 1 && payload && typeof payload === 'object') {
      try {
        ws.send(JSON.stringify(payload));
      } catch (_) {}
    }
  });
}

const transcriptPill = document.getElementById('transcriptPill');
const versionTag = document.getElementById('versionTag');
const eyeBadge = document.getElementById('eyeBadge');
let transcriptHideTimer = null;

function setVersionLabel(label) {
  const clean = (label || '').trim();
  if (versionTag) {
    versionTag.textContent = clean;
    versionTag.classList.toggle('visible', Boolean(clean));
  }
  if (ipcRenderer && clean) {
    ipcRenderer.send('orb-version', clean);
  }
}

try {
  const params = new URLSearchParams(window.location.search || '');
  const qVer = params.get('version');
  if (qVer) setVersionLabel(qVer);
} catch (_) {}

function setTranscript(text, isFinal = false) {
  if (!transcriptPill) return;
  if (transcriptHideTimer) {
    clearTimeout(transcriptHideTimer);
    transcriptHideTimer = null;
  }
  const clean = (text || '').trim();
  if (!clean) {
    transcriptPill.textContent = '';
    transcriptPill.classList.remove('visible', 'final');
    return;
  }
  transcriptPill.textContent = clean;
  transcriptPill.classList.add('visible');
  transcriptPill.classList.toggle('final', Boolean(isFinal));
  if (isFinal) {
    transcriptHideTimer = setTimeout(() => {
      transcriptPill.classList.remove('visible', 'final');
      transcriptHideTimer = null;
    }, 3500);
  }
}

function connectWebSocket() {
  try {
    ws = new WebSocket(WS_URL);

    ws.onopen = () => {
      reconnectDelay = 1000; // Reset backoff on success
      if (ipcRenderer) {
        ipcRenderer.send('orb-ws-status', 'connected');
      }
    };

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === 'meta' && data.version) {
          setVersionLabel(String(data.version));
          return;
        }
        if (data.type === 'transcript') {
          setTranscript(data.text || '', Boolean(data.is_final));
          return;
        }
        if (data.type === 'approval.request') {
          if (ipcRenderer) ipcRenderer.send('approval-request', data);
          return;
        }
        if (data.type === 'eye.state') {
          if (eyeBadge) {
            const active = Boolean(data.active);
            eyeBadge.textContent = `👁 ${String(data.level || 'L0')}`;
            eyeBadge.classList.toggle('visible', active);
          }
          return;
        }
        if (data.type === 'task.update') {
          return;
        }
        if (data.state) {
          if (previewTimer) {
            clearTimeout(previewTimer);
            previewTimer = null;
          }
          if (data.state === 'idle') {
            setTranscript('', false);
          }
          setOrbState(data.state, data.level || 0.0);
        }
      } catch (err) {
        // Silent
      }
    };

    ws.onclose = (event) => {
      ws = null;
      if (ipcRenderer) {
        ipcRenderer.send('orb-ws-status', 'disconnected');
      }
      // If backend rejected auth (code 1008), back off to 10s so stale tokenless clients don't spam logs/CPU
      if (event && event.code === 1008) {
        reconnectDelay = 10000;
        setTimeout(connectWebSocket, reconnectDelay);
        return;
      }
      // Smooth fast reconnect capped at 1.5s so overlay attaches immediately after backend boots
      setTimeout(connectWebSocket, reconnectDelay);
      reconnectDelay = Math.min(1500, Math.round(reconnectDelay * 1.25));
    };

    ws.onerror = () => {
      if (ws) ws.close();
    };
  } catch (e) {
    setTimeout(connectWebSocket, reconnectDelay);
    reconnectDelay = Math.min(5000, reconnectDelay * 2);
  }
}

// ── 8. DEMO MODE (?demo=1) FOR STANDALONE TESTING ──────────────────────────
const isDemoMode = window.location.search.includes('demo=1');

if (isDemoMode) {
  const demoCycle = [
    { state: 'listening', dur: 5000 },
    { state: 'thinking',  dur: 4000 },
    { state: 'speaking',  dur: 6000 },
    { state: 'idle',      dur: 3500 },
  ];
  let demoIdx = 0;

  function runDemoStep() {
    const step = demoCycle[demoIdx];
    demoIdx = (demoIdx + 1) % demoCycle.length;

    const startTime = Date.now();
    const interval = setInterval(() => {
      const elapsed = Date.now() - startTime;
      if (elapsed >= step.dur) {
        clearInterval(interval);
        runDemoStep();
        return;
      }
      const t = elapsed / 1000;
      let level = 0.0;
      if (step.state === 'listening') {
        level = 0.15 + 0.55 * Math.abs(Math.sin(t * 5.0) * Math.cos(t * 2.2));
      } else if (step.state === 'speaking') {
        level = 0.25 + 0.65 * Math.abs(Math.sin(t * 8.5) * Math.sin(t * 3.0));
      }
      setOrbState(step.state, level);
    }, 33);
  }

  // Start demo immediately
  if (!versionTag || !versionTag.textContent) {
    setVersionLabel('demo · 180x180');
  }
  setTranscript('Listening for Bujji...', false);
  runDemoStep();
} else {
  // Connect to Python OrbBridge WebSocket
  connectWebSocket();
}
