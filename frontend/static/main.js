document.addEventListener('DOMContentLoaded', () => {
    // DOM Elements
    const chatContainer = document.getElementById('chatContainer');
    const messageInput = document.getElementById('messageInput');
    const sendBtn = document.getElementById('sendBtn');
    const micBtn = document.getElementById('micBtn');
    const langToggle = document.getElementById('langToggle');
    const statusText = document.getElementById('statusText');
    const voiceVisualizer = document.getElementById('voiceVisualizer');
    
    // State
    let currentLang = 'en';
    let isRecording = false;
    let wsChat = null;
    let wsVoice = null;
    let mediaRecorder = null;
    let audioContext = null;
    let analyser = null;
    let dataArray = null;
    let animationId = null;

    // Initialize WebSockets
    function initWebSockets() {
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const host = window.location.host || 'localhost:8000';
        
        wsChat = new WebSocket(`${protocol}//${host}/ws/chat`);
        
        wsChat.onopen = () => {
            showToast('Connected to Bujji AI', 'success');
            statusText.textContent = 'Ready';
        };
        
        wsChat.onmessage = (event) => {
            const data = JSON.parse(event.data);
            if (data.type === 'message') {
                removeTypingIndicator();
                addMessage(data.content, 'bujji', data.language);
            }
        };
        
        wsChat.onclose = () => {
            showToast('Disconnected from Bujji AI', 'error');
            statusText.textContent = 'Disconnected. Retrying...';
            setTimeout(initWebSockets, 3000);
        };
    }

    initWebSockets();

    // Event Listeners
    sendBtn.addEventListener('click', sendMessage);
    messageInput.addEventListener('keypress', (e) => {
        if (e.key === 'Enter') sendMessage();
    });

    langToggle.addEventListener('click', () => {
        currentLang = currentLang === 'en' ? 'te' : 'en';
        langToggle.textContent = currentLang === 'en' ? 'EN' : 'తె';
    });

    // Voice Recording (Hold to speak)
    micBtn.addEventListener('mousedown', startRecording);
    micBtn.addEventListener('mouseup', stopRecording);
    micBtn.addEventListener('mouseleave', () => { if(isRecording) stopRecording(); });
    
    // Keyboard Shortcut
    document.addEventListener('keydown', (e) => {
        if (e.ctrlKey && e.key === 'm') {
            e.preventDefault();
            if (!isRecording) startRecording();
        }
    });
    document.addEventListener('keyup', (e) => {
        if (e.key === 'm' && isRecording) { // Basic handling for keyup
            stopRecording();
        }
    });

    // Sidebar Tabs
    document.querySelectorAll('.tab-btn').forEach(btn => {
        btn.addEventListener('click', (e) => {
            document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
            document.querySelectorAll('.panel-content').forEach(p => p.classList.remove('active'));
            
            e.target.classList.add('active');
            const tabId = e.target.getAttribute('data-tab');
            const panel = document.getElementById(`${tabId}Panel`);
            if (panel) panel.classList.add('active');
        });
    });

    // Quick Actions
    document.querySelectorAll('.chip').forEach(chip => {
        chip.addEventListener('click', (e) => {
            messageInput.value = e.target.textContent.replace(/[^\w\s]/gi, '').trim();
            sendMessage();
        });
    });

    // Functions
    function sendMessage() {
        const text = messageInput.value.trim();
        if (!text) return;
        
        // Auto detect Telugu based on unicode block
        const isTelugu = /[\u0C00-\u0C7F]/.test(text);
        const lang = isTelugu ? 'te' : currentLang;

        // Hide welcome screen if it exists
        const welcome = document.querySelector('.welcome-screen');
        if (welcome) welcome.style.display = 'none';

        addMessage(text, 'user', lang);
        messageInput.value = '';
        
        // Send via API or WS
        if (wsChat && wsChat.readyState === WebSocket.OPEN) {
            wsChat.send(text); // Basic sending
            addTypingIndicator();
        } else {
            // Fallback to REST
            addTypingIndicator();
            fetch('/api/chat', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ message: text, language: lang })
            })
            .then(res => res.json())
            .then(data => {
                removeTypingIndicator();
                addMessage(data.response, 'bujji', data.language);
            })
            .catch(err => {
                removeTypingIndicator();
                showToast('Error communicating with Bujji', 'error');
            });
        }
    }

    function addMessage(text, sender, lang) {
        const msgDiv = document.createElement('div');
        msgDiv.className = `message ${sender}`;
        
        const time = new Date().toLocaleTimeString([], {hour: '2-digit', minute:'2-digit'});
        const langBadge = lang === 'te' ? 'తెలుగు' : 'English';
        
        msgDiv.innerHTML = `
            <div class="msg-bubble">${text}</div>
            <div class="msg-info">
                <span>${time}</span>
                <span class="lang-badge">${langBadge}</span>
            </div>
        `;
        
        chatContainer.appendChild(msgDiv);
        chatContainer.scrollTop = chatContainer.scrollHeight;
    }

    function addTypingIndicator() {
        const msgDiv = document.createElement('div');
        msgDiv.className = `message bujji typing-indicator-msg`;
        msgDiv.innerHTML = `<div class="msg-bubble">Thinking<span class="typing-dots"></span></div>`;
        chatContainer.appendChild(msgDiv);
        chatContainer.scrollTop = chatContainer.scrollHeight;
    }

    function removeTypingIndicator() {
        const ind = document.querySelector('.typing-indicator-msg');
        if (ind) ind.remove();
    }

    // Audio Visualizer Logic
    async function startRecording() {
        if (isRecording) return;
        isRecording = true;
        micBtn.classList.add('recording');
        voiceVisualizer.classList.remove('hidden');
        statusText.textContent = 'Listening...';
        
        try {
            const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            audioContext = new (window.AudioContext || window.webkitAudioContext)();
            analyser = audioContext.createAnalyser();
            const source = audioContext.createMediaStreamSource(stream);
            source.connect(analyser);
            
            analyser.fftSize = 64;
            const bufferLength = analyser.frequencyBinCount;
            dataArray = new Uint8Array(bufferLength);
            
            visualize();
            
            // In a real app, also start MediaRecorder to send audio via WS
        } catch (err) {
            console.error('Error accessing microphone:', err);
            showToast('Microphone access denied', 'error');
            stopRecording();
        }
    }

    function stopRecording() {
        if (!isRecording) return;
        isRecording = false;
        micBtn.classList.remove('recording');
        voiceVisualizer.classList.add('hidden');
        statusText.textContent = 'Processing...';
        
        if (animationId) cancelAnimationFrame(animationId);
        if (audioContext) audioContext.close();
        
        // Trigger a fake voice interaction response
        addTypingIndicator();
        setTimeout(() => {
            removeTypingIndicator();
            addMessage("I heard you, processing voice input...", 'bujji', currentLang);
            statusText.textContent = 'Ready';
        }, 1500);
    }

    function visualize() {
        if (!isRecording) return;
        animationId = requestAnimationFrame(visualize);
        analyser.getByteFrequencyData(dataArray);
        
        const bars = document.querySelectorAll('.audio-bars .bar');
        const step = Math.floor(dataArray.length / bars.length);
        
        bars.forEach((bar, i) => {
            const val = dataArray[i * step];
            const percent = Math.max(10, (val / 255) * 100);
            bar.style.height = `${percent}%`;
        });
    }

    // System Polling
    function pollSystemStatus() {
        fetch('/api/system/info')
            .then(res => res.json())
            .then(data => {
                document.getElementById('cpuStat').textContent = `${data.cpu_percent}%`;
                document.getElementById('ramStat').textContent = `${data.ram_percent}%`;
            })
            .catch(console.error);
    }
    
    setInterval(pollSystemStatus, 5000);
    setTimeout(pollSystemStatus, 1000); // Initial poll

    // Toast Utility
    function showToast(message, type = 'info') {
        const container = document.getElementById('toastContainer');
        const toast = document.createElement('div');
        toast.className = `toast ${type}`;
        toast.textContent = message;
        container.appendChild(toast);
        
        setTimeout(() => {
            toast.style.opacity = '0';
            setTimeout(() => toast.remove(), 300);
        }, 3000);
    }
});
