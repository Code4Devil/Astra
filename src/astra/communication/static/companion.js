/**
 * Astra Floating AI Companion — Core Client Controller
 * Complete Nixi Feature Suite (heynixi.app)
 * 
 * Features:
 * 01 Push-to-Talk (Right Ctrl & Right Alt) with Live Speech
 * 02 Quick Tasks Stay Small
 * 03 Confirmation Guard
 * 04 & 05 To-Do List & Quick Checklists
 * 06 Timers in the Notch
 * 07 Focus Session (Pomodoro) + Break
 * 08 Stopwatch in the Notch
 * 09 Keep PC Awake (Caffeine)
 * 10 Song Controls
 * 11 Gentle Water Reminder & Tracker
 * 12 Drop a File onto the Notch (The Shelf)
 * 13 Volume, Brightness, and Battery in the Notch
 * 14 Dictate Anywhere with Smart Cleanup (Right Alt)
 * 15 Take Astra Anywhere (Desktop Dragging)
 */

(function () {
    'use strict';

    // Core Elements
    const root = document.getElementById('companion-root');
    const avatarCard = document.getElementById('avatar-card');
    const eyeLeft = document.getElementById('eye-left');
    const eyeRight = document.getElementById('eye-right');
    const closeBtn = document.getElementById('close-widget-btn');

    // Mode Buttons
    const btnCommand = document.getElementById('btn-mode-command');
    const btnDictate = document.getElementById('btn-mode-dictate');
    const btnWrite = document.getElementById('btn-mode-write');
    const btnDrawer = document.getElementById('btn-toggle-drawer');
    const drawerOnlySInput = document.getElementById('drawer-only-s-input');

    // Stream & Notch Indicators
    const dockAudioBars = document.getElementById('dock-audio-bars');
    const dockSpeechStream = document.getElementById('dock-speech-stream');
    const dockStreamText = document.getElementById('dock-stream-text');
    const dockDots = document.getElementById('dock-dots');
    const btnCopyResponse = document.getElementById('btn-copy-response');
    const notchDropBanner = document.getElementById('notch-drop-banner');
    const notchTimerPill = document.getElementById('notch-timer-pill');
    const notchTimerText = document.getElementById('notch-timer-text');
    const notchCaffeinePill = document.getElementById('notch-caffeine-pill');

    // Drawer Deck & Tabs
    const promptDeck = document.getElementById('prompt-deck');
    const deckTabs = document.querySelectorAll('.deck-tab');
    const companionForm = document.getElementById('companion-form');
    const companionInput = document.getElementById('companion-input');

    // Nixi Feature Controls
    const btnToggleCaffeine = document.getElementById('btn-toggle-caffeine');
    const btnLogWater = document.getElementById('btn-log-water');
    const waterCountDisplay = document.getElementById('water-count-display');
    const todoForm = document.getElementById('todo-form');
    const todoInput = document.getElementById('todo-input');
    const todoList = document.getElementById('todo-list');
    const todoBadge = document.getElementById('todo-badge');
    const shelfList = document.getElementById('shelf-list');
    const shelfBadge = document.getElementById('shelf-badge');

    // Timer Controls
    const btnFocusStart = document.getElementById('btn-focus-start');
    const btnStopwatchToggle = document.getElementById('btn-stopwatch-toggle');
    const btnStopwatchReset = document.getElementById('btn-stopwatch-reset');

    // System Sliders
    const volSlider = document.getElementById('system-vol-slider');
    const volValue = document.getElementById('system-vol-value');
    const brightSlider = document.getElementById('system-bright-slider');
    const brightValue = document.getElementById('system-bright-value');
    const batteryDisplay = document.getElementById('system-battery-display');

    // State Variables
    let currentMode = 'command';
    let isListening = false;
    let isSpeaking = false;
    let isThinking = false;
    let resetTimer = null;
    let isOnlyS = localStorage.getItem('astra_only_s') === 'true';
    let currentResponseText = '';

    // Active Notch Timer / Stopwatch State
    let activeTimerSec = 0;
    let timerInterval = null;
    let timerMode = null; // 'timer' | 'focus' | 'break' | 'stopwatch'
    let stopwatchSec = 0;
    let isCaffeineActive = false;

    const DEFAULT_STATUS = 'Ready.';
    dockStreamText.textContent = DEFAULT_STATUS;

    // --------------------------------------------------------------------------
    // 1. Wayland Dynamic Window Resizing Bridge
    // --------------------------------------------------------------------------
    let lastSentW = 0;
    let lastSentH = 0;

    function sendWindowResize() {
        if (!window.webkit || !window.webkit.messageHandlers || !window.webkit.messageHandlers.astra) {
            return;
        }
        const rect = root.getBoundingClientRect();
        const w = Math.max(300, Math.ceil(rect.width) + 16);
        const h = Math.max(42, Math.ceil(rect.height) + 12);
        if (Math.abs(w - lastSentW) > 1 || Math.abs(h - lastSentH) > 1) {
            lastSentW = w;
            lastSentH = h;
            window.webkit.messageHandlers.astra.postMessage({
                action: 'resize',
                width: w,
                height: h
            });
        }
    }

    function notifyWindowResize() {
        sendWindowResize();
        requestAnimationFrame(() => {
            sendWindowResize();
            setTimeout(sendWindowResize, 150);
            setTimeout(sendWindowResize, 320);
        });
    }

    if (window.ResizeObserver) {
        const ro = new ResizeObserver(() => sendWindowResize());
        ro.observe(root);
        ro.observe(avatarCard);
    }

    avatarCard.addEventListener('transitionend', () => sendWindowResize());

    // --------------------------------------------------------------------------
    // 2. Eye State Animations
    // --------------------------------------------------------------------------
    function setEyeState(state) {
        eyeLeft.classList.remove('speaking', 'listening', 'thinking');
        eyeRight.classList.remove('speaking', 'listening', 'thinking');
        avatarCard.classList.remove('speaking', 'listening', 'thinking');

        if (state && state !== 'idle') {
            eyeLeft.classList.add(state);
            eyeRight.classList.add(state);
            avatarCard.classList.add(state);
        }
    }

    function triggerBlink() {
        if (isListening || isThinking) return;
        eyeLeft.classList.add('blink');
        eyeRight.classList.add('blink');
        setTimeout(() => {
            eyeLeft.classList.remove('blink');
            eyeRight.classList.remove('blink');
        }, 220);
    }

    setInterval(() => {
        if (Math.random() > 0.35) triggerBlink();
    }, 4000);

    // Gaze tracking
    window.addEventListener('mousemove', (e) => {
        if (isThinking || isSpeaking) return;
        const rect = avatarCard.getBoundingClientRect();
        const centerX = rect.left + rect.width / 2;
        const centerY = rect.top + rect.height / 2;
        const dx = (e.clientX - centerX) / (window.innerWidth / 2);
        const dy = (e.clientY - centerY) / (window.innerHeight / 2);
        const moveX = Math.max(-2, Math.min(2, dx * 2));
        const moveY = Math.max(-1.5, Math.min(1.5, dy * 1.5));

        eyeLeft.style.transform = `translate(${moveX}px, ${moveY}px)`;
        eyeRight.style.transform = `translate(${moveX}px, ${moveY}px)`;
    });

    // --------------------------------------------------------------------------
    // 3. Nixi Mode Switching
    // --------------------------------------------------------------------------
    async function setMode(mode) {
        currentMode = mode;
        avatarCard.setAttribute('data-mode', mode);

        if (btnCommand) btnCommand.classList.toggle('active', mode === 'command');
        if (btnDictate) btnDictate.classList.toggle('active', mode === 'dictate');
        if (btnWrite) btnWrite.classList.toggle('active', mode === 'write');

        if (mode === 'dictate') {
            avatarCard.classList.add('mode-dictate');
            avatarCard.classList.remove('mode-write');
            showInlineSpeech("Dictate: Hold Right Alt & talk");
            scheduleDefaultReset(3500);
        } else if (mode === 'write') {
            avatarCard.classList.add('mode-write');
            avatarCard.classList.remove('mode-dictate');
            showInlineSpeech("Write: Ask for a draft");
            scheduleDefaultReset(3500);
        } else {
            avatarCard.classList.remove('mode-dictate', 'mode-write');
            showInlineSpeech("Command: Hold Right Ctrl");
            scheduleDefaultReset(3000);
        }

        try {
            await fetch('/api/mode', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mode: mode })
            });
        } catch (e) { }
    }

    if (btnCommand) btnCommand.addEventListener('click', () => setMode('command'));
    if (btnDictate) btnDictate.addEventListener('click', () => setMode('dictate'));
    if (btnWrite) btnWrite.addEventListener('click', () => setMode('write'));

    // --------------------------------------------------------------------------
    // 4. Drawer & Deck Tabs
    // --------------------------------------------------------------------------
    if (btnDrawer) {
        btnDrawer.addEventListener('click', () => {
            promptDeck.classList.toggle('hidden');
            if (!promptDeck.classList.contains('hidden')) {
                companionInput.focus();
                refreshAllData();
            }
            notifyWindowResize();
        });
    }

    deckTabs.forEach(tab => {
        tab.addEventListener('click', () => {
            const target = tab.getAttribute('data-tab');
            deckTabs.forEach(t => t.classList.remove('active'));
            document.querySelectorAll('.deck-tab-content').forEach(c => c.classList.remove('active'));
            tab.classList.add('active');
            const targetEl = document.getElementById(target);
            if (targetEl) targetEl.classList.add('active');
            notifyWindowResize();
        });
    });

    // --------------------------------------------------------------------------
    // 5. Timers, Focus & Stopwatch in the Notch (Features 06, 07, 08)
    // --------------------------------------------------------------------------
    function formatTime(totalSec) {
        const m = Math.floor(totalSec / 60);
        const s = totalSec % 60;
        return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
    }

    function startTimer(seconds, label = 'timer') {
        if (timerInterval) clearInterval(timerInterval);
        activeTimerSec = seconds;
        timerMode = label;
        updateTimerDisplay();
        notchTimerPill.classList.remove('hidden');
        notifyWindowResize();

        timerInterval = setInterval(() => {
            activeTimerSec--;
            updateTimerDisplay();

            if (activeTimerSec <= 0) {
                clearInterval(timerInterval);
                timerInterval = null;
                onTimerFinished();
            }
        }, 1000);
    }

    function updateTimerDisplay() {
        const icon = timerMode === 'focus' ? '🎯' : (timerMode === 'break' ? '☕' : (timerMode === 'stopwatch' ? '⏱️' : '⏱️'));
        notchTimerPill.querySelector('.pill-icon').textContent = icon;
        notchTimerText.textContent = formatTime(activeTimerSec);
    }

    function onTimerFinished() {
        if (timerMode === 'focus') {
            // Pomodoro: Focus ends, start 5m break automatically (Feature 07)
            showInlineSpeech("Focus complete! 5 min break starting.");
            triggerAlertAudio("Focus session complete. Enjoy your break.");
            setTimeout(() => {
                startTimer(300, 'break');
            }, 3000);
        } else if (timerMode === 'break') {
            showInlineSpeech("Break is over! Ready to focus.");
            triggerAlertAudio("Break is over. Ready to focus.");
            notchTimerPill.classList.add('hidden');
            timerMode = null;
        } else {
            showInlineSpeech("Timer Done!");
            triggerAlertAudio("Timer finished.");
            setTimeout(() => {
                notchTimerPill.classList.add('hidden');
                timerMode = null;
                notifyWindowResize();
            }, 5000);
        }
    }

    function triggerAlertAudio(text) {
        fetch('/api/tts/system_play', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text: text })
        }).catch(() => {});
    }

    function stopTimer() {
        if (timerInterval) clearInterval(timerInterval);
        timerInterval = null;
        timerMode = null;
        notchTimerPill.classList.add('hidden');
        if (btnStopwatchToggle) btnStopwatchToggle.textContent = 'Start';
        notifyWindowResize();
    }

    notchTimerPill.addEventListener('click', () => {
        stopTimer();
        showInlineSpeech("Timer stopped");
        scheduleDefaultReset(2000);
    });

    // Quick countdown buttons
    document.querySelectorAll('[data-timer]').forEach(btn => {
        btn.addEventListener('click', () => {
            const sec = parseInt(btn.getAttribute('data-timer') || '300');
            startTimer(sec, 'timer');
            promptDeck.classList.add('hidden');
            notifyWindowResize();
        });
    });

    // Focus Session (25 min)
    if (btnFocusStart) {
        btnFocusStart.addEventListener('click', () => {
            startTimer(1500, 'focus'); // 25 minutes
            promptDeck.classList.add('hidden');
            notifyWindowResize();
        });
    }

    // Stopwatch (Count up)
    if (btnStopwatchToggle) {
        btnStopwatchToggle.addEventListener('click', () => {
            if (timerInterval && timerMode === 'stopwatch') {
                clearInterval(timerInterval);
                timerInterval = null;
                btnStopwatchToggle.textContent = 'Resume';
            } else {
                if (timerMode !== 'stopwatch') stopwatchSec = 0;
                timerMode = 'stopwatch';
                btnStopwatchToggle.textContent = 'Pause';
                notchTimerPill.classList.remove('hidden');
                notifyWindowResize();

                timerInterval = setInterval(() => {
                    stopwatchSec++;
                    activeTimerSec = stopwatchSec;
                    updateTimerDisplay();
                }, 1000);
            }
        });
    }

    if (btnStopwatchReset) {
        btnStopwatchReset.addEventListener('click', () => {
            stopTimer();
            stopwatchSec = 0;
        });
    }

    // --------------------------------------------------------------------------
    // 6. Keep PC Awake / Caffeine (Feature 09)
    // --------------------------------------------------------------------------
    async function toggleCaffeine() {
        const nextState = !isCaffeineActive;
        try {
            const res = await fetch('/api/nixi/caffeine', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ enable: nextState, minutes: 60 })
            });
            const data = await res.json();
            isCaffeineActive = !!data.active;
            updateCaffeineUI();
        } catch (e) { }
    }

    function updateCaffeineUI() {
        if (btnToggleCaffeine) btnToggleCaffeine.classList.toggle('active', isCaffeineActive);
        notchCaffeinePill.classList.toggle('hidden', !isCaffeineActive);
        notifyWindowResize();
    }

    if (btnToggleCaffeine) btnToggleCaffeine.addEventListener('click', toggleCaffeine);
    notchCaffeinePill.addEventListener('click', () => {
        toggleCaffeine();
        showInlineSpeech("PC sleep restored");
        scheduleDefaultReset(2000);
    });

    // --------------------------------------------------------------------------
    // 7. Water Intake Tracker (Feature 11)
    // --------------------------------------------------------------------------
    async function fetchWater() {
        try {
            const res = await fetch('/api/nixi/water');
            const data = await res.json();
            if (waterCountDisplay) waterCountDisplay.textContent = `${data.count || 0}/${data.target || 8}`;
        } catch (e) { }
    }

    if (btnLogWater) {
        btnLogWater.addEventListener('click', async () => {
            try {
                const res = await fetch('/api/nixi/water/log', { method: 'POST' });
                const data = await res.json();
                if (waterCountDisplay) waterCountDisplay.textContent = `${data.count || 0}/${data.target || 8}`;
                showInlineSpeech(`Logged water! 💧 ${data.count}/${data.target}`);
                scheduleDefaultReset(3000);
            } catch (e) { }
        });
    }

    // --------------------------------------------------------------------------
    // 8. To-Do List Management (Features 04 & 05)
    // --------------------------------------------------------------------------
    async function fetchTodos() {
        try {
            const res = await fetch('/api/nixi/todos');
            const data = await res.json();
            renderTodos(data.todos || []);
        } catch (e) { }
    }

    function renderTodos(todos) {
        if (!todoList) return;
        const pendingCount = todos.filter(t => !t.done).length;
        if (todoBadge) todoBadge.textContent = String(pendingCount);

        if (todos.length === 0) {
            todoList.innerHTML = '<div class="empty-state">No pending tasks. You\'re all caught up!</div>';
            return;
        }

        todoList.innerHTML = '';
        todos.forEach(item => {
            const row = document.createElement('div');
            row.className = `todo-item ${item.done ? 'done' : ''}`;
            row.innerHTML = `
                <input type="checkbox" class="todo-checkbox" ${item.done ? 'checked' : ''}>
                <span class="todo-text">${escapeHtml(item.title)}</span>
                <button type="button" class="todo-delete-btn" title="Delete">✕</button>
            `;
            const cb = row.querySelector('.todo-checkbox');
            cb.addEventListener('change', async () => {
                await fetch(`/api/nixi/todos/${item.id}/toggle`, { method: 'POST' });
                fetchTodos();
            });
            const del = row.querySelector('.todo-delete-btn');
            del.addEventListener('click', async () => {
                await fetch(`/api/nixi/todos/${item.id}`, { method: 'DELETE' });
                fetchTodos();
            });
            todoList.appendChild(row);
        });
        notifyWindowResize();
    }

    if (todoForm) {
        todoForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            const title = (todoInput.value || '').trim();
            if (!title) return;
            todoInput.value = '';
            try {
                await fetch('/api/nixi/todos', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ title: title })
                });
                fetchTodos();
            } catch (err) { }
        });
    }

    // --------------------------------------------------------------------------
    // 9. Drop a File onto the Notch (The Shelf - Feature 12)
    // --------------------------------------------------------------------------
    async function fetchShelf() {
        try {
            const res = await fetch('/api/nixi/shelf');
            const data = await res.json();
            renderShelf(data.files || []);
        } catch (e) { }
    }

    function renderShelf(files) {
        if (!shelfList) return;
        if (shelfBadge) shelfBadge.textContent = String(files.length);

        if (files.length === 0) {
            shelfList.innerHTML = '<div class="empty-state">Shelf is empty. Drag and drop any file onto the notch!</div>';
            return;
        }

        shelfList.innerHTML = '';
        files.forEach(file => {
            const row = document.createElement('div');
            row.className = 'shelf-item';
            row.innerHTML = `
                <span class="shelf-icon">📄</span>
                <span class="shelf-name" title="${escapeHtml(file.path)}">${escapeHtml(file.name)}</span>
                <button type="button" class="shelf-btn copy-shelf-btn" title="Copy Path">Copy</button>
                <button type="button" class="shelf-btn del-shelf-btn" title="Remove">✕</button>
            `;
            row.querySelector('.copy-shelf-btn').addEventListener('click', () => {
                if (navigator.clipboard) navigator.clipboard.writeText(file.path);
                showInlineSpeech("Copied path to clipboard");
                scheduleDefaultReset(2000);
            });
            row.querySelector('.del-shelf-btn').addEventListener('click', async () => {
                await fetch(`/api/nixi/shelf/${file.id}`, { method: 'DELETE' });
                fetchShelf();
            });
            shelfList.appendChild(row);
        });
        notifyWindowResize();
    }

    // Drag and Drop File Handlers on Notch
    avatarCard.addEventListener('dragover', (e) => {
        e.preventDefault();
        e.stopPropagation();
        avatarCard.classList.add('drag-over');
        notchDropBanner.classList.remove('hidden');
        dockStreamText.classList.add('hidden');
    });

    avatarCard.addEventListener('dragleave', (e) => {
        e.preventDefault();
        e.stopPropagation();
        avatarCard.classList.remove('drag-over');
        notchDropBanner.classList.add('hidden');
        dockStreamText.classList.remove('hidden');
    });

    avatarCard.addEventListener('drop', async (e) => {
        e.preventDefault();
        e.stopPropagation();
        avatarCard.classList.remove('drag-over');
        notchDropBanner.classList.add('hidden');
        dockStreamText.classList.remove('hidden');

        let droppedPath = '';
        let droppedName = '';

        if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
            const file = e.dataTransfer.files[0];
            droppedName = file.name;
            droppedPath = file.path || file.name;
        } else {
            const text = e.dataTransfer.getData('text/plain') || e.dataTransfer.getData('text/uri-list');
            if (text) {
                droppedPath = text.trim().replace(/^file:\/\//, '');
                droppedName = droppedPath.split('/').pop() || 'Dropped File';
            }
        }

        if (droppedPath) {
            try {
                await fetch('/api/nixi/shelf', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ path: droppedPath, name: droppedName })
                });
                showInlineSpeech(`✓ Added to Shelf: ${droppedName}`);
                fetchShelf();
                scheduleDefaultReset(3500);
            } catch (err) { }
        }
    });

    // --------------------------------------------------------------------------
    // 10. System Quick Glance & Sliders (Feature 13)
    // --------------------------------------------------------------------------
    async function fetchSystemGlance() {
        try {
            const res = await fetch('/api/nixi/system_glance');
            const data = await res.json();
            if (volSlider && data.volume !== undefined) {
                volSlider.value = data.volume;
                if (volValue) volValue.textContent = `${data.volume}%`;
            }
            if (brightSlider && data.brightness !== undefined) {
                brightSlider.value = data.brightness;
                if (brightValue) brightValue.textContent = `${data.brightness}%`;
            }
            if (batteryDisplay) {
                if (data.battery !== null && data.battery !== undefined) {
                    const icon = data.charging ? '⚡' : '🔋';
                    batteryDisplay.textContent = `${icon} Battery: ${data.battery}% ${data.charging ? '(Charging)' : ''}`;
                } else {
                    batteryDisplay.textContent = '⚡ Connected to AC Power';
                }
            }
        } catch (e) { }
    }

    if (volSlider) {
        volSlider.addEventListener('input', () => {
            if (volValue) volValue.textContent = `${volSlider.value}%`;
            fetch('/api/nixi/system_control', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ control: 'volume', value: volSlider.value })
            }).catch(() => {});
        });
    }

    if (brightSlider) {
        brightSlider.addEventListener('input', () => {
            if (brightValue) brightValue.textContent = `${brightSlider.value}%`;
            fetch('/api/nixi/system_control', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ control: 'brightness', value: brightSlider.value })
            }).catch(() => {});
        });
    }

    function refreshAllData() {
        fetchWater();
        fetchTodos();
        fetchShelf();
        fetchSystemGlance();
        fetch('/api/nixi/caffeine').then(r => r.json()).then(data => {
            isCaffeineActive = !!data.active;
            updateCaffeineUI();
        }).catch(() => {});
    }

    // --------------------------------------------------------------------------
    // 11. Command Execution & Voice Parsing
    // --------------------------------------------------------------------------
    async function executeCommand(query) {
        if (!query || !query.trim()) return;
        const q = query.trim().toLowerCase();

        // 1. Direct local handlers for quick Nixi features (02: Quick tasks stay small)
        if (q.startsWith("set timer") || q.startsWith("timer for") || q.startsWith("set a timer")) {
            const match = q.match(/(\d+)\s*(min|minute|sec|second|hour)/);
            if (match) {
                const val = parseInt(match[1]);
                const unit = match[2];
                const sec = unit.startsWith('h') ? val * 3600 : (unit.startsWith('s') ? val : val * 60);
                startTimer(sec, 'timer');
                showInlineSpeech(`Timer set for ${val} ${unit}`);
                triggerAlertAudio(`Timer set for ${val} ${unit}`);
                scheduleDefaultReset(3000);
                return;
            }
        } else if (q.includes("stopwatch")) {
            if (q.includes("start")) {
                if (btnStopwatchToggle) btnStopwatchToggle.click();
                showInlineSpeech("Stopwatch started");
                return;
            } else if (q.includes("stop") || q.includes("reset")) {
                stopTimer();
                showInlineSpeech("Stopwatch stopped");
                return;
            }
        } else if (q.includes("focus") || q.includes("pomodoro")) {
            startTimer(1500, 'focus');
            showInlineSpeech("Focus session started (25m)");
            triggerAlertAudio("Focus session started for 25 minutes.");
            scheduleDefaultReset(3000);
            return;
        } else if (q.includes("keep pc awake") || q.includes("stay awake") || q.includes("caffeine")) {
            toggleCaffeine();
            showInlineSpeech(isCaffeineActive ? "Keeping PC awake" : "PC sleep restored");
            scheduleDefaultReset(3000);
            return;
        } else if (q.startsWith("add to-do") || q.startsWith("add to my to-do") || q.startsWith("add to todo") || q.startsWith("todo ")) {
            const task = query.replace(/^add (to-do|to my to-do|to todo|todo)\s*(:|-)?\s*/i, '').trim();
            if (task) {
                await fetch('/api/nixi/todos', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ title: task })
                });
                fetchTodos();
                showInlineSpeech(`Added to-do: "${task}"`);
                scheduleDefaultReset(3000);
                return;
            }
        }

        // 2. Standard Reasoning Engine Turn with Streaming Text + Simultaneous Neural Piper Speech
        setEyeState('thinking');
        showInlineSpeech("Thinking...");

        try {
            const response = await fetch('/api/run/stream', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ query: query.trim(), speak: true })
            });

            if (!response.ok || !response.body) {
                const res = await fetch('/api/run', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ query: query.trim() })
                });
                const data = await res.json();
                const reply = data.ai_response || data.response || data.result || data.message || "I'm here.";
                await streamAndSpeak(reply);
                return;
            }

            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let accumulatedText = "";
            let buffer = "";
            let firstToken = true;

            while (true) {
                const { value, done } = await reader.read();
                if (done) break;

                buffer += decoder.decode(value, { stream: true });
                const lines = buffer.split('\n');
                buffer = lines.pop();

                for (let i = 0; i < lines.length; i++) {
                    const line = lines[i].trim();
                    if (line.startsWith('data: ')) {
                        try {
                            const data = JSON.parse(line.slice(6));
                            if (data.delta) {
                                if (firstToken) {
                                    setEyeState('speaking');
                                    firstToken = false;
                                }
                                accumulatedText += data.delta;
                                setBubbleAnswer(accumulatedText);
                            } else if (data.content && !accumulatedText) {
                                accumulatedText = data.content;
                                setBubbleAnswer(accumulatedText);
                            }
                        } catch (e) { }
                    }
                }
            }

            if (!accumulatedText) {
                accumulatedText = "I'm with you.";
                setBubbleAnswer(accumulatedText);
            }

            const words = accumulatedText.split(/\s+/).filter(Boolean);
            const durationSec = Math.max(1.5, words.length * 0.35);
            setTimeout(() => {
                setEyeState('idle');
            }, durationSec * 1000);

            scheduleDefaultReset(18000);
        } catch (err) {
            showInlineSpeech("Error running command");
            setEyeState('idle');
            scheduleDefaultReset(3000);
        }
    }

    // Prompt Form Submit
    companionForm.addEventListener('submit', (e) => {
        e.preventDefault();
        const q = companionInput.value.trim();
        if (q) {
            companionInput.value = '';
            promptDeck.classList.add('hidden');
            notifyWindowResize();
            executeCommand(q);
        }
    });

    // --------------------------------------------------------------------------
    // 12. Dynamic Teleprompter & Speech Streaming
    // --------------------------------------------------------------------------
    function escapeHtml(text) {
        if (!text) return '';
        return String(text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;');
    }

    function formatBubbleContent(text) {
        if (!text) return '';
        const escaped = escapeHtml(text);
        return escaped.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
    }

    function setBubbleAnswer(text) {
        if (resetTimer) clearTimeout(resetTimer);
        currentResponseText = text;
        dockSpeechStream.classList.remove('hidden');
        dockStreamText.innerHTML = formatBubbleContent(text);
        dockStreamText.title = text;

        if (btnCopyResponse) {
            btnCopyResponse.classList.remove('hidden');
            btnCopyResponse.classList.remove('copied');
            const lbl = btnCopyResponse.querySelector('.copy-label');
            if (lbl) lbl.textContent = 'Copy';
        }

        avatarCard.classList.remove('expanded-medium', 'expanded-large', 'expanded-xlarge', 'active-stream');
        if (text.length > 240) {
            avatarCard.classList.add('expanded-xlarge');
        } else if (text.length > 100) {
            avatarCard.classList.add('expanded-large');
        } else if (text.length > 35) {
            avatarCard.classList.add('expanded-medium');
        } else {
            avatarCard.classList.add('active-stream');
        }
        notifyWindowResize();
    }

    async function streamAndSpeak(text, knownDuration) {
        if (!text) return;
        if (resetTimer) clearTimeout(resetTimer);

        setEyeState('speaking');
        setBubbleAnswer(text);

        const words = text.split(/\s+/).filter(Boolean);
        let durationSec = knownDuration || Math.max(1.8, words.length * 0.36);

        if (!knownDuration) {
            try {
                const ttsRes = await fetch('/api/tts/system_play', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ text: text })
                });
                const ttsData = await ttsRes.json();
                if (ttsData.duration && ttsData.duration > 0) {
                    durationSec = ttsData.duration;
                }
            } catch (e) { }
        }

        await new Promise(r => setTimeout(r, Math.max(800, durationSec * 1000)));
        setEyeState('idle');
        scheduleDefaultReset(18000);
    }

    function showInlineSpeech(text) {
        if (resetTimer) clearTimeout(resetTimer);
        dockSpeechStream.classList.remove('hidden');
        dockStreamText.textContent = text;
        dockStreamText.title = text;
        if (btnCopyResponse) btnCopyResponse.classList.add('hidden');
        avatarCard.classList.remove('expanded-medium', 'expanded-large', 'expanded-xlarge', 'active-stream');
        if (text.length > 240) {
            avatarCard.classList.add('expanded-xlarge');
        } else if (text.length > 100) {
            avatarCard.classList.add('expanded-large');
        } else if (text.length > 35) {
            avatarCard.classList.add('expanded-medium');
        } else {
            avatarCard.classList.add('active-stream');
        }
        notifyWindowResize();
    }

    function scheduleDefaultReset(delayMs = 18000) {
        if (resetTimer) clearTimeout(resetTimer);
        resetTimer = setTimeout(() => {
            currentResponseText = '';
            if (btnCopyResponse) btnCopyResponse.classList.add('hidden');
            avatarCard.classList.remove('expanded-medium', 'expanded-large', 'expanded-xlarge', 'active-stream', 'speaking', 'listening', 'thinking');
            dockStreamText.textContent = DEFAULT_STATUS;
            dockStreamText.removeAttribute('title');
            notifyWindowResize();
        }, delayMs);
    }

    // --------------------------------------------------------------------------
    // 13. Push-to-Talk SSE Event Handlers (Right Ctrl & Right Alt)
    // --------------------------------------------------------------------------
    function connectEventStream() {
        try {
            const evtSource = new EventSource('/api/events');
            evtSource.onmessage = (e) => {
                try {
                    const evt = JSON.parse(e.data);
                    if (evt.event_type === 'perception.voice.state' && evt.data) {
                        const d = evt.data;
                        if (d.action === 'listening_start') {
                            if (resetTimer) clearTimeout(resetTimer);
                            isListening = true;
                            if (btnCopyResponse) btnCopyResponse.classList.add('hidden');
                            setEyeState('listening');

                            const mode = d.mode || currentMode;
                            if (btnCommand) btnCommand.classList.toggle('active', mode === 'command');
                            if (btnDictate) btnDictate.classList.toggle('active', mode === 'dictate');
                            if (btnWrite) btnWrite.classList.toggle('active', mode === 'write');

                            if (mode === 'dictate') {
                                dockStreamText.textContent = 'Dictating...';
                                avatarCard.classList.add('mode-dictate');
                                avatarCard.classList.remove('mode-write');
                            } else if (mode === 'write') {
                                dockStreamText.textContent = 'Writing draft...';
                                avatarCard.classList.add('mode-write');
                                avatarCard.classList.remove('mode-dictate');
                            } else {
                                dockStreamText.textContent = 'Listening...';
                                avatarCard.classList.remove('mode-dictate', 'mode-write');
                            }
                            avatarCard.classList.remove('expanded-medium', 'expanded-large', 'expanded-xlarge');
                            avatarCard.classList.add('active-stream');
                            notifyWindowResize();

                        } else if (d.action === 'listening_stop') {
                            isListening = false;
                            if (btnCopyResponse) btnCopyResponse.classList.add('hidden');
                            setEyeState('thinking');
                            const prompt = d.prompt || d.text || (dockStreamText.textContent || '').trim();
                            if (prompt && !['Listening...', 'Dictating...', 'Writing draft...', 'Transcribing...'].includes(prompt)) {
                                dockStreamText.textContent = `"${prompt}"`;
                            } else {
                                dockStreamText.textContent = 'Thinking...';
                            }
                            notifyWindowResize();

                        } else if (d.action === 'interim_transcript') {
                            const interim = d.text || d.prompt || '';
                            if (interim) {
                                dockSpeechStream.classList.remove('hidden');
                                dockStreamText.textContent = interim;
                                dockStreamText.title = interim;
                                avatarCard.classList.remove('expanded-medium', 'expanded-large', 'expanded-xlarge', 'active-stream');
                                if (interim.length > 240) {
                                    avatarCard.classList.add('expanded-xlarge');
                                } else if (interim.length > 100) {
                                    avatarCard.classList.add('expanded-large');
                                } else if (interim.length > 35) {
                                    avatarCard.classList.add('expanded-medium');
                                } else {
                                    avatarCard.classList.add('active-stream');
                                }
                                notifyWindowResize();
                            }

                        } else if (d.action === 'transcript') {
                            showInlineSpeech(`"${d.prompt}"`);
                            setEyeState('thinking');

                        } else if (d.action === 'stream_token') {
                            const fullText = d.text || '';
                            if (fullText) {
                                setEyeState('speaking');
                                setBubbleAnswer(fullText);
                                notifyWindowResize();
                            }

                        } else if (d.action === 'dictated') {
                            const typed = d.typed || '';
                            showInlineSpeech(`✓ Dictated: "${typed}"`);
                            setEyeState('idle');
                            scheduleDefaultReset(4000);

                        } else if (d.action === 'reply') {
                            setEyeState('speaking');
                            setBubbleAnswer(d.response);
                            const words = (d.response || '').split(/\s+/).filter(Boolean);
                            const durSec = d.duration || Math.max(1.5, words.length * 0.35);
                            setTimeout(() => {
                                setEyeState('idle');
                            }, Math.max(800, durSec * 1000));
                            scheduleDefaultReset(18000);

                        } else if (d.action === 'no_speech') {
                            setEyeState('idle');
                            if (btnCopyResponse) btnCopyResponse.classList.add('hidden');
                            dockStreamText.textContent = DEFAULT_STATUS;
                            dockStreamText.removeAttribute('title');
                            avatarCard.classList.remove('expanded-medium', 'expanded-large', 'expanded-xlarge', 'active-stream');
                            notifyWindowResize();
                        }
                    }
                } catch (err) { }
            };
            evtSource.onerror = () => {
                try { evtSource.close(); } catch (e) { }
                setTimeout(connectEventStream, 2000);
            };
        } catch (e) { }
    }

    // --------------------------------------------------------------------------
    // 14. Dragging & Hotkey Listeners (Right Ctrl & Right Alt)
    // --------------------------------------------------------------------------
    if (closeBtn) {
        closeBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.astra) {
                window.webkit.messageHandlers.astra.postMessage({ action: 'close' });
            }
        });
    }

    avatarCard.addEventListener('mousedown', (e) => {
        if (e.target.closest('button') || e.target.closest('input')) return;
        if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.astra) {
            window.webkit.messageHandlers.astra.postMessage({ action: 'drag' });
        }
    });

    let localCtrlDown = false;
    let localAltDown = false;

    window.addEventListener('keydown', (e) => {
        if (e.code === 'ControlRight' && !localCtrlDown) {
            localCtrlDown = true;
            fetch('/api/hotkey/right_ctrl?state=down', { method: 'POST' }).catch(() => {});
        }
        if (e.code === 'AltRight' && !localAltDown) {
            localAltDown = true;
            fetch('/api/hotkey/right_alt?state=down', { method: 'POST' }).catch(() => {});
        }
    });

    window.addEventListener('keyup', (e) => {
        if (e.code === 'ControlRight' && localCtrlDown) {
            localCtrlDown = false;
            fetch('/api/hotkey/right_ctrl?state=up', { method: 'POST' }).catch(() => {});
        }
        if (e.code === 'AltRight' && localAltDown) {
            localAltDown = false;
            fetch('/api/hotkey/right_alt?state=up', { method: 'POST' }).catch(() => {});
        }
    });

    // --------------------------------------------------------------------------
    // 15. Only S & Response Copy
    // --------------------------------------------------------------------------
    function setOnlySMode(enabled) {
        isOnlyS = !!enabled;
        localStorage.setItem('astra_only_s', isOnlyS ? 'true' : 'false');
        if (drawerOnlySInput) drawerOnlySInput.checked = isOnlyS;

        if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.astra) {
            window.webkit.messageHandlers.astra.postMessage({
                action: 'workspace_mode',
                only_s: isOnlyS
            });
        }
        fetch('/api/overlay/workspace_mode', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ only_s: isOnlyS })
        }).catch(() => {});
    }

    if (drawerOnlySInput) {
        drawerOnlySInput.addEventListener('change', () => setOnlySMode(drawerOnlySInput.checked));
    }

    if (btnCopyResponse) {
        btnCopyResponse.addEventListener('click', async (e) => {
            e.stopPropagation();
            if (!currentResponseText) return;
            try {
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    await navigator.clipboard.writeText(currentResponseText);
                }
            } catch (err) { }
            if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.astra) {
                window.webkit.messageHandlers.astra.postMessage({ action: 'copy', text: currentResponseText });
            }
            fetch('/api/action/copy_text', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text: currentResponseText })
            }).catch(() => {});

            btnCopyResponse.classList.add('copied');
            const lbl = btnCopyResponse.querySelector('.copy-label');
            if (lbl) lbl.textContent = 'Copied!';
            setTimeout(() => {
                btnCopyResponse.classList.remove('copied');
                if (lbl) lbl.textContent = 'Copy';
            }, 1800);
        });
    }

    // Quick chips in drawer
    document.querySelectorAll('.mini-chip[data-cmd]').forEach(chip => {
        chip.addEventListener('click', () => {
            const cmd = chip.getAttribute('data-cmd');
            if (cmd) {
                promptDeck.classList.add('hidden');
                notifyWindowResize();
                executeCommand(cmd);
            }
        });
    });

    if (isOnlyS) setOnlySMode(true);

    // Initial setup
    connectEventStream();
    refreshAllData();
    setTimeout(notifyWindowResize, 150);

})();
