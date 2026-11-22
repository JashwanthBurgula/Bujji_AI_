// Auth module
const Auth = {
    token: localStorage.getItem('bujji_token'),
    user: JSON.parse(localStorage.getItem('bujji_user') || 'null'),
    
    async login(username, password) {
        try {
            const response = await fetch('/api/v1/auth/login', {
                method: 'POST',
                headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
                body: new URLSearchParams({ username, password })
            });
            
            if (!response.ok) {
                const data = await response.json().catch(() => ({}));
                throw new Error(data.detail || 'Login failed');
            }
            
            const data = await response.json();
            this.token = data.access_token;
            // Decode basic info if needed or fetch user
            this.user = { username: username }; // simplified
            
            localStorage.setItem('bujji_token', this.token);
            localStorage.setItem('bujji_user', JSON.stringify(this.user));
            
            return true;
        } catch (error) {
            console.error('Login error:', error);
            throw error;
        }
    },
    
    logout() {
        this.token = null;
        this.user = null;
        localStorage.removeItem('bujji_token');
        localStorage.removeItem('bujji_user');
        if (BujjiWS.ws) {
            BujjiWS.ws.close();
            BujjiWS.ws = null;
        }
        UI.showLogin();
    },
    
    getHeaders() {
        return {
            'Authorization': `Bearer ${this.token}`,
            'Content-Type': 'application/json'
        };
    }
};

// API module
const API = {
    BASE: '/api/v1',
    
    async fetchWithAuth(endpoint, options = {}) {
        const headers = Auth.getHeaders();
        const res = await fetch(`${this.BASE}${endpoint}`, { ...options, headers });
        if (res.status === 401) {
            Auth.logout();
            throw new Error('Unauthorized');
        }
        return res;
    },
    
    async chat(message, language = 'auto') {
        // Fallback for chat via REST API if needed
        return this.fetchWithAuth('/chat', {
            method: 'POST',
            body: JSON.stringify({ message, language })
        });
    },

    async getHistory() {
        // Mocking structure, adjust based on actual API
        try {
            const res = await this.fetchWithAuth('/chat/history');
            if (res.ok) return await res.json();
            return [];
        } catch (e) {
            console.error(e);
            return [];
        }
    },
    async getMemories() {
        return [{content: "Mock memory"}]; // Implement via this.fetchWithAuth
    },
    async getNotes() {
        return [];
    },
    async createNote(title, content) {
        return this.fetchWithAuth('/notes', {
            method: 'POST',
            body: JSON.stringify({ title, content })
        });
    },
    async getReminders() {
        return [];
    },
    async getSystemStatus() {
        return { online: true };
    },
    async getSystemInfo() {
        return { version: '1.0' };
    }
};

// WebSocket module
const BujjiWS = {
    ws: null,
    reconnectTimer: null,
    
    connect() {
        if (!Auth.token) return;
        
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        // Use relative hostname or configured base
        const wsUrl = `${protocol}//${window.location.host}/ws/v1/chat?token=${Auth.token}`;
        
        this.ws = new WebSocket(wsUrl);
        
        this.ws.onopen = () => {
            console.log('WS Connected');
            UI.setStatus(true);
            if (this.reconnectTimer) clearInterval(this.reconnectTimer);
        };
        
        this.ws.onmessage = (event) => {
            try {
                const data = JSON.parse(event.data);
                this.handleMessage(data);
            } catch (e) {
                console.error("WS parse error", e);
            }
        };
        
        this.ws.onclose = () => {
            console.log('WS Disconnected');
            UI.setStatus(false);
            this.ws = null;
            this.reconnectTimer = setTimeout(() => this.connect(), 5000);
        };
        
        this.ws.onerror = (error) => {
            console.error('WS Error:', error);
            this.ws.close();
        };
    },
    
    handleMessage(data) {
        if (data.type === 'thinking') {
            UI.showThinking();
        } else if (data.type === 'message') {
            UI.hideThinking();
            UI.addMessage('bujji', data.content);
        } else if (data.type === 'error') {
            UI.hideThinking();
            UI.addMessage('bujji', `Error: ${data.content}`);
        } else if (data.role === 'assistant' || data.content) {
            UI.hideThinking();
            UI.addMessage('bujji', data.content);
        }
    },
    
    send(message, language = 'auto') {
        if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
            UI.addMessage('bujji', 'System offline. Attempting to reconnect...');
            this.connect();
            return;
        }
        
        UI.addMessage('user', message);
        UI.showThinking();
        
        this.ws.send(JSON.stringify({
            message: message,
            language: language
        }));
    }
};

// UI module
const UI = {
    elements: {
        loginScreen: document.getElementById('login-screen'),
        chatScreen: document.getElementById('chat-screen'),
        loginForm: document.getElementById('login-form'),
        loginError: document.getElementById('login-error'),
        messageList: document.getElementById('message-list'),
        chatInput: document.getElementById('chat-input'),
        thinkingInd: document.getElementById('thinking-indicator'),
        statusDot: document.querySelector('.status-dot'),
        statusText: document.querySelector('.status-text'),
        userGreeting: document.getElementById('user-greeting'),
        navLinks: document.querySelectorAll('.nav-links a'),
        views: document.querySelectorAll('.view'),
        viewTitle: document.getElementById('current-view-title'),
        memoriesContainer: document.getElementById('memories-container'),
        notesContainer: document.getElementById('notes-container'),
        remindersContainer: document.getElementById('reminders-container')
    },
    
    showLogin() {
        this.elements.loginScreen.classList.add('active');
        this.elements.loginScreen.classList.remove('hidden');
        this.elements.chatScreen.classList.add('hidden');
        this.elements.chatScreen.classList.remove('active');
    },
    
    showChat() {
        this.elements.loginScreen.classList.add('hidden');
        this.elements.loginScreen.classList.remove('active');
        this.elements.chatScreen.classList.add('active');
        this.elements.chatScreen.classList.remove('hidden');
        
        if (Auth.user) {
            this.elements.userGreeting.textContent = `Welcome, ${Auth.user.username}`;
        }
    },
    
    addMessage(role, content, language) {
        const wrapper = document.createElement('div');
        wrapper.className = `message-wrapper ${role}`;
        
        let innerHTML = '';
        if (role === 'bujji') {
            innerHTML += `<div class="bujji-avatar"></div>`;
        }
        
        // Escape HTML
        const safeContent = content.replace(/</g, "&lt;").replace(/>/g, "&gt;");
        
        innerHTML += `<div class="message-content">${safeContent}</div>`;
        wrapper.innerHTML = innerHTML;
        
        // Insert before thinking indicator if present, otherwise append
        this.elements.messageList.insertBefore(wrapper, this.elements.thinkingInd);
        
        // Scroll to bottom
        this.elements.messageList.scrollTop = this.elements.messageList.scrollHeight;
    },
    
    showThinking() {
        this.elements.thinkingInd.classList.remove('hidden');
        this.elements.messageList.scrollTop = this.elements.messageList.scrollHeight;
    },
    
    hideThinking() {
        this.elements.thinkingInd.classList.add('hidden');
    },
    
    setStatus(online) {
        if (online) {
            this.elements.statusDot.classList.remove('offline');
            this.elements.statusText.textContent = 'Online';
        } else {
            this.elements.statusDot.classList.add('offline');
            this.elements.statusText.textContent = 'Offline';
        }
    },
    
    navigate(targetId) {
        // Update nav active state
        this.elements.navLinks.forEach(link => {
            if (link.dataset.target === targetId) {
                link.classList.add('active');
                this.elements.viewTitle.textContent = link.textContent;
            } else {
                link.classList.remove('active');
            }
        });
        
        // Update views
        this.elements.views.forEach(view => {
            if (view.id === targetId) {
                view.classList.add('active');
                view.classList.remove('hidden');
            } else {
                view.classList.remove('active');
                view.classList.add('hidden');
            }
        });
    },

    renderMemories(data) {
        if (!data || data.length === 0) {
            this.elements.memoriesContainer.innerHTML = '<p class="empty-state">No memories found.</p>';
            return;
        }
        this.elements.memoriesContainer.innerHTML = data.map(m => `<div class="glass-card" style="padding:15px;margin-bottom:10px;">${m.content}</div>`).join('');
    },

    renderNotes(data) {
        if (!data || data.length === 0) {
            this.elements.notesContainer.innerHTML = '<p class="empty-state">No notes found.</p>';
            return;
        }
        this.elements.notesContainer.innerHTML = data.map(n => `<div class="glass-card" style="padding:15px;margin-bottom:10px;"><h3>${n.title}</h3><p>${n.content}</p></div>`).join('');
    },

    renderReminders(data) {
        if (!data || data.length === 0) {
            this.elements.remindersContainer.innerHTML = '<p class="empty-state">No reminders found.</p>';
            return;
        }
        this.elements.remindersContainer.innerHTML = data.map(r => `<div class="glass-card" style="padding:15px;margin-bottom:10px;">${r.title}</div>`).join('');
    }
};

function pollStatus() {
    setInterval(async () => {
        try {
            if (Auth.token) {
                const status = await API.getSystemStatus();
                if (BujjiWS.ws && BujjiWS.ws.readyState === WebSocket.OPEN) {
                    UI.setStatus(status.online);
                }
            }
        } catch (e) {
            // Ignore for polling
        }
    }, 30000);
}

function loadUserName() {
    if (Auth.user && Auth.user.username) {
        UI.elements.userGreeting.textContent = `Welcome, ${Auth.user.username}`;
    }
}

// App Initialization
document.addEventListener('DOMContentLoaded', async () => {
    if (Auth.token) {
        UI.showChat();
        BujjiWS.connect();
        loadUserName();
        pollStatus();
    } else {
        UI.showLogin();
    }
    
    // Login Handling
    UI.elements.loginForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const user = document.getElementById('username').value;
        const pass = document.getElementById('password').value;
        const btn = document.getElementById('login-btn');
        
        UI.elements.loginError.textContent = '';
        btn.disabled = true;
        btn.textContent = 'Logging in...';
        
        try {
            await Auth.login(user, pass);
            UI.showChat();
            BujjiWS.connect();
            loadUserName();
            pollStatus();
        } catch (err) {
            UI.elements.loginError.textContent = err.message;
        } finally {
            btn.disabled = false;
            btn.textContent = 'Login';
        }
    });
    
    // Logout
    document.getElementById('logout-btn').addEventListener('click', () => {
        Auth.logout();
    });
    
    // Chat Sending
    const sendBtn = document.getElementById('send-btn');
    const chatInput = UI.elements.chatInput;
    
    const sendMessage = () => {
        const text = chatInput.value.trim();
        if (text) {
            BujjiWS.send(text);
            chatInput.value = '';
            chatInput.style.height = 'auto'; // Reset height
        }
    };
    
    sendBtn.addEventListener('click', sendMessage);
    
    chatInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            sendMessage();
        }
    });
    
    // Auto-resize textarea
    chatInput.addEventListener('input', function() {
        this.style.height = 'auto';
        this.style.height = (this.scrollHeight) + 'px';
    });
    
    // Navigation
    UI.elements.navLinks.forEach(link => {
        link.addEventListener('click', async (e) => {
            e.preventDefault();
            const target = link.dataset.target;
            UI.navigate(target);
            
            // Fetch data based on view
            if (target === 'memories-view') {
                const data = await API.getMemories();
                UI.renderMemories(data);
            } else if (target === 'notes-view') {
                const data = await API.getNotes();
                UI.renderNotes(data);
            } else if (target === 'reminders-view') {
                const data = await API.getReminders();
                UI.renderReminders(data);
            }
        });
    });
    
    // Mic button stub
    document.getElementById('mic-btn').addEventListener('click', () => {
        alert('Voice input is not yet fully implemented in this demo.');
    });
});
