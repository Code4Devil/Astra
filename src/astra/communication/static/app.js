/**
 * Astra Web UI Controller — Ultra-Fast Multi-Provider & Synchronous Teleprompter Edition
 * Features:
 * - Word-by-word voice synchronized teleprompter (single active line at a time)
 * - Complete Conversation History Drawer with instant recall, search, replay & copy
 * - Cloud LLM (Groq, OpenAI, Gemini) and Local Ollama with AMD Radeon Vulkan GPU
 */

document.addEventListener('DOMContentLoaded', () => {
    // 1. Initialize Kinetic Text Eye
    const eye = new TextEye('eye-canvas');

    // DOM Elements
    const commandForm = document.getElementById('command-form');
    const userInput = document.getElementById('user-input');
    const sendBtn = document.getElementById('send-btn');
    const voiceBtn = document.getElementById('voice-btn');
    const responseContainer = document.getElementById('response-container');
    const responseBody = document.getElementById('response-body');
    const responseDomain = document.getElementById('response-domain');
    const taskProgressList = document.getElementById('task-progress-list');
    const closeResponseBtn = document.getElementById('close-response-btn');

    // Voice Mode Elements
    const voiceModeToggle = document.getElementById('voice-mode-toggle');
    const voiceModeLabel = document.getElementById('voice-mode-label');
    const speakResponseBtn = document.getElementById('speak-response-btn');
    const voiceListeningIndicator = document.getElementById('voice-listening-indicator');
    const voiceSpeakingIndicator = document.getElementById('voice-speaking-indicator');

    // Security Modal Elements
    const securityModal = document.getElementById('security-modal');
    const securityDesc = document.getElementById('security-desc');
    const securityActionName = document.getElementById('security-action-name');
    const securityReqId = document.getElementById('security-req-id');
    const approveBtn = document.getElementById('approve-btn');
    const denyBtn = document.getElementById('deny-btn');

    // API Key Settings Modal Elements
    const apiKeyModal = document.getElementById('api-key-modal');
    const closeApiModalBtn = document.getElementById('close-api-modal-btn');
    const apiKeyInput = document.getElementById('api-key-input');
    const saveApiKeyBtn = document.getElementById('save-api-key-btn');
    const clearApiKeyBtn = document.getElementById('clear-api-key-btn');
    const apiProviderHint = document.getElementById('api-provider-hint');

    // Conversation History Drawer Elements
    const historyDrawer = document.getElementById('history-drawer');
    const closeHistoryBtn = document.getElementById('close-history-btn');
    const clearHistoryBtn = document.getElementById('clear-history-btn');
    const historySearchInput = document.getElementById('history-search-input');
    const historyItemsList = document.getElementById('history-items-list');
    const historyToggleBtn = document.getElementById('history-toggle-btn');
    const cardHistoryBtn = document.getElementById('card-history-btn');
    const historyBadge = document.getElementById('history-badge');

    // HUD Status Pills
    const llmPill = document.getElementById('llm-pill');
    const llmStatusText = document.getElementById('llm-status-text');
    const eventPill = document.getElementById('event-pill');
    const eventStatusText = document.getElementById('event-status-text');

    // Memory Drawer
    const memoryToggleBtn = document.getElementById('memory-toggle-btn');
    const memoryDrawer = document.getElementById('memory-drawer');
    const closeMemoryBtn = document.getElementById('close-memory-btn');
    const memoryItemsList = document.getElementById('memory-items-list');

    // Runtime state
    let currentPendingChallengeId = null;
    let sseSource = null;
    let isVoiceModeActive = true;
    let isAstraSpeaking = false;
    let isListeningSpeech = false;
    let lastSpokenResponse = '';
    let lastActivePrompt = '';
    let currentSpeechRecognition = null;
    let speechPrimed = false;
    let currentTtsAudio = null;

    // Synchronous Teleprompter Loop
    let teleprompterAnimFrame = null;

    // Flight tracking to prevent race conditions
    let currentFlightId = 0;
    let hasSpokenForFlight = false;

    // Restore last conversation from sessionStorage so refresh never resets to introduction
    const savedPrompt = sessionStorage.getItem('astra_last_prompt');
    const savedResponse = sessionStorage.getItem('astra_last_response');
    if (savedPrompt && savedResponse && responseBody) {
        lastActivePrompt = savedPrompt;
        lastSpokenResponse = savedResponse;
        renderTeleprompterCompleted(savedPrompt, savedResponse);
    }

    // Set initial voice pill UI to ON
    if (voiceModeToggle) {
        voiceModeToggle.classList.add('active');
        if (voiceModeLabel) voiceModeLabel.textContent = 'VOICE: ON';
    }

    // Speech Audio Priming (unblock HTML5 Audio autoplay cleanly without triggering Firefox libspeechd banner)
    function primeSpeechAudio() {
        if (!speechPrimed) {
            speechPrimed = true;
            try {
                const silent = new Audio("data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA");
                silent.volume = 0.01;
                silent.play().catch(() => {});
            } catch (_) {}
        }
    }
    window.addEventListener('click', primeSpeechAudio, { passive: true });
    window.addEventListener('keydown', primeSpeechAudio, { passive: true });
    window.addEventListener('touchstart', primeSpeechAudio, { passive: true });

    // ============================================================
    // CONVERSATION HISTORY ARCHIVE SYSTEM
    // ============================================================
    function getStoredHistory() {
        try {
            return JSON.parse(localStorage.getItem('astra_conversation_history') || '[]');
        } catch (_) {
            return [];
        }
    }

    function saveHistoryEntry(query, answer, domain = 'GENERAL', model = 'Astra Brain') {
        const history = getStoredHistory();
        const entry = {
            id: Date.now(),
            query: query,
            answer: answer,
            domain: domain,
            model: model,
            time: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
        };
        history.unshift(entry);
        if (history.length > 50) history.pop(); // Keep last 50
        try {
            localStorage.setItem('astra_conversation_history', JSON.stringify(history));
        } catch (_) {}
        updateHistoryUI();
    }

    function updateHistoryUI(filterText = '') {
        const history = getStoredHistory();
        if (historyBadge) historyBadge.textContent = history.length;

        if (!historyItemsList) return;

        const filtered = filterText
            ? history.filter(h => h.query.toLowerCase().includes(filterText.toLowerCase()) || h.answer.toLowerCase().includes(filterText.toLowerCase()))
            : history;

        if (filtered.length === 0) {
            historyItemsList.innerHTML = `<p class="placeholder-text">${filterText ? 'No matching answers found.' : 'No previous conversations recorded yet.'}</p>`;
            return;
        }

        historyItemsList.innerHTML = '';
        filtered.forEach(item => {
            const el = document.createElement('div');
            el.className = 'history-entry';
            el.innerHTML = `
                <div class="history-header">
                    <span class="history-query-text">◈ "${escapeHtml(item.query)}"</span>
                    <span class="history-time">${escapeHtml(item.time)}</span>
                </div>
                <div class="history-meta-tag">[${escapeHtml(item.domain)}] • ${escapeHtml(item.model || 'Astra')}</div>
                <div class="history-answer-body">${escapeHtml(item.answer).replace(/\n/g, '<br>')}</div>
                <div class="history-item-actions">
                    <button type="button" class="history-action-btn replay-btn">🔊 Replay</button>
                    <button type="button" class="history-action-btn copy-btn">📋 Copy</button>
                </div>
            `;

            el.querySelector('.replay-btn').addEventListener('click', () => {
                if (historyDrawer) historyDrawer.classList.add('hidden');
                executeTeleprompterSpeech(item.query, item.answer);
            });

            const copyBtn = el.querySelector('.copy-btn');
            copyBtn.addEventListener('click', () => {
                navigator.clipboard.writeText(item.answer);
                copyBtn.textContent = '✓ Copied!';
                setTimeout(() => { copyBtn.textContent = '📋 Copy'; }, 2000);
            });

            historyItemsList.appendChild(el);
        });
    }

    function openHistory() {
        if (historyDrawer) {
            historyDrawer.classList.remove('hidden');
            updateHistoryUI();
            if (historySearchInput) historySearchInput.focus();
        }
    }

    if (historyToggleBtn) historyToggleBtn.addEventListener('click', openHistory);
    if (cardHistoryBtn) cardHistoryBtn.addEventListener('click', openHistory);
    if (closeHistoryBtn) closeHistoryBtn.addEventListener('click', () => historyDrawer.classList.add('hidden'));

    if (clearHistoryBtn) {
        clearHistoryBtn.addEventListener('click', () => {
            if (confirm('Clear all conversation history?')) {
                localStorage.removeItem('astra_conversation_history');
                updateHistoryUI();
            }
        });
    }

    if (historySearchInput) {
        historySearchInput.addEventListener('input', (e) => {
            updateHistoryUI(e.target.value.trim());
        });
    }

    // Initialize History Badge count on startup
    updateHistoryUI();

    // ============================================================
    // SYNCHRONOUS WORD-BY-WORD VOICE TELEPROMPTER ENGINE
    // ============================================================
    function cleanTextForSpeech(raw) {
        if (!raw) return '';
        return raw
            .replace(/```[\s\S]*?```/g, 'Code block omitted.')
            .replace(/`([^`]+)`/g, '$1')
            .replace(/[◈•*#~_◆⌥➤]/g, ' ')
            .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
            .replace(/https?:\/\/\S+/g, 'link')
            .replace(/\s+/g, ' ')
            .trim();
    }

    /**
     * Splits text into sentence lines and calculates proportional timing
     * windows for every single word based on character weight.
     */
    function prepareTeleprompterLines(cleanText, totalAudioSeconds = 4.0) {
        const rawSentences = cleanText.match(/[^.!?]+[.!?]+|[^.!?]+$/g) || [cleanText];
        const lines = [];

        let globalWordIndex = 0;
        let totalWeight = 0;

        rawSentences.forEach((rawSent, sIdx) => {
            const sTrim = rawSent.trim();
            if (!sTrim) return;

            const words = sTrim.split(/\s+/).filter(Boolean);
            if (words.length === 0) return;

            const lineObj = {
                sentenceIndex: sIdx,
                fullText: sTrim,
                words: []
            };

            words.forEach(w => {
                const punctBonus = /[.,!?;:]$/.test(w) ? 2.5 : 0;
                const weight = Math.max(2, w.length) + punctBonus;
                totalWeight += weight;

                lineObj.words.push({
                    globalIndex: globalWordIndex++,
                    word: w,
                    weight: weight
                });
            });

            lines.push(lineObj);
        });

        // Assign start & end timestamps to each word
        let accumulatedWeight = 0;
        lines.forEach(line => {
            line.words.forEach(wObj => {
                wObj.startTime = (accumulatedWeight / totalWeight) * totalAudioSeconds;
                accumulatedWeight += wObj.weight;
                wObj.endTime = (accumulatedWeight / totalWeight) * totalAudioSeconds;
            });
        });

        return lines;
    }

    function stopTeleprompter() {
        if (teleprompterAnimFrame) {
            cancelAnimationFrame(teleprompterAnimFrame);
            teleprompterAnimFrame = null;
        }
        if (currentTtsAudio) {
            try { currentTtsAudio.pause(); currentTtsAudio.currentTime = 0; } catch (_) {}
            currentTtsAudio = null;
        }
    }

    function renderTeleprompterCompleted(promptText, fullAnswerText) {
        showResponseBox();
        const cleanSummary = cleanTextForSpeech(fullAnswerText);
        const shortPreview = cleanSummary.length > 180 ? cleanSummary.substring(0, 180) + "..." : cleanSummary;

        responseBody.innerHTML = `
            <div class="kinetic-teleprompter">
                <div class="teleprompter-user-query">
                    <span class="query-label">◈ PROMPT:</span>
                    <span class="query-text">"${escapeHtml(promptText)}"</span>
                </div>
                <div class="teleprompter-stage">
                    <div style="font-size: 1.05rem; color:#e2f1ff; line-height: 1.6; font-family:var(--font-mono);">
                        "${escapeHtml(shortPreview)}"
                    </div>
                </div>
                <div class="teleprompter-footer">
                    <span style="color:#00ff88; font-weight:600;">✓ SPOKEN COMPLETED</span>
                    <button type="button" class="view-history-link" id="view-full-history-inline">📜 View Full Answer in History</button>
                </div>
            </div>
        `;

        document.getElementById('view-full-history-inline')?.addEventListener('click', openHistory);
    }

    /**
     * Executes the Synchronous Teleprompter:
     * - Only renders a single line / sentence in the viewing stage
     * - Lights up words word-by-word with the spoken audio
     * - Smoothly advances line-by-line until completion
     */
    function executeTeleprompterSpeech(promptText, rawAnswerText) {
        const cleanText = cleanTextForSpeech(rawAnswerText);
        if (!cleanText) return;

        stopTeleprompter();

        lastActivePrompt = promptText;
        lastSpokenResponse = rawAnswerText;
        showResponseBox();
        isAstraSpeaking = true;
        eye.setState('speaking');
        voiceBtn.classList.add('speaking');
        if (voiceSpeakingIndicator) voiceSpeakingIndicator.style.display = 'inline';
        if (voiceListeningIndicator) voiceListeningIndicator.style.display = 'none';

        // Mount Teleprompter Shell
        responseBody.innerHTML = `
            <div class="kinetic-teleprompter">
                <div class="teleprompter-user-query">
                    <span class="query-label">◈ PROMPT:</span>
                    <span class="query-text">"${escapeHtml(promptText)}"</span>
                </div>
                <div class="teleprompter-stage">
                    <div class="active-speaking-line" id="speaking-line-container">
                        <span class="teleprompter-word active-word">Listening...</span>
                    </div>
                </div>
                <div class="teleprompter-footer">
                    <span id="teleprompter-progress" class="voice-wave-indicator">
                        <span class="voice-wave-bar"></span>
                        <span class="voice-wave-bar"></span>
                        <span class="voice-wave-bar"></span>
                        <span class="voice-wave-bar"></span>
                        <span id="line-counter" style="margin-left: 6px; color:#7dd3fc; font-weight:600;">SYNCING...</span>
                    </span>
                    <button type="button" class="view-history-link" id="teleprompter-history-btn">📜 Full History</button>
                </div>
            </div>
        `;

        document.getElementById('teleprompter-history-btn')?.addEventListener('click', openHistory);

        const speakingLineContainer = document.getElementById('speaking-line-container');
        const lineCounter = document.getElementById('line-counter');

        const wordCount = cleanText.split(/\s+/).length;
        let estimatedDuration = Math.max(1.8, wordCount / 3.2);

        // Fetch Neural Audio Stream
        const snippet = cleanText.length > 350 ? cleanText.substring(0, 350) + "..." : cleanText;
        const ttsUrl = `/api/tts?text=${encodeURIComponent(snippet)}`;
        const audio = new Audio(ttsUrl);
        currentTtsAudio = audio;

        let teleprompterLines = prepareTeleprompterLines(cleanText, estimatedDuration);
        let activeLineIndex = -1;

        function renderActiveLine(lineIdx) {
            if (activeLineIndex === lineIdx || !teleprompterLines[lineIdx]) return;
            activeLineIndex = lineIdx;
            const currentLine = teleprompterLines[lineIdx];

            if (lineCounter) {
                lineCounter.textContent = `LINE ${lineIdx + 1} OF ${teleprompterLines.length}`;
            }

            if (speakingLineContainer) {
                speakingLineContainer.innerHTML = currentLine.words.map((w) =>
                    `<span class="teleprompter-word" id="tp-word-${w.globalIndex}">${escapeHtml(w.word)}</span>`
                ).join(' ');
            }
        }

        function updateWordLighting(currentTime) {
            let activeWordObj = null;
            let activeLIdx = 0;

            for (let l = 0; l < teleprompterLines.length; l++) {
                const line = teleprompterLines[l];
                for (let w = 0; w < line.words.length; w++) {
                    const wObj = line.words[w];
                    if (currentTime >= wObj.startTime && currentTime <= wObj.endTime) {
                        activeWordObj = wObj;
                        activeLIdx = l;
                        break;
                    }
                    if (currentTime > wObj.endTime) {
                        activeLIdx = l;
                    }
                }
                if (activeWordObj) break;
            }

            renderActiveLine(activeLIdx);

            const currentLine = teleprompterLines[activeLIdx];
            if (currentLine) {
                currentLine.words.forEach(wObj => {
                    const el = document.getElementById(`tp-word-${wObj.globalIndex}`);
                    if (!el) return;

                    if (activeWordObj && wObj.globalIndex === activeWordObj.globalIndex) {
                        el.className = 'teleprompter-word active-word';
                    } else if (currentTime >= wObj.endTime) {
                        el.className = 'teleprompter-word spoken';
                    } else {
                        el.className = 'teleprompter-word';
                    }
                });
            }
        }

        function startSyncLoop() {
            function syncFrame() {
                if (!isAstraSpeaking) return;
                const curTime = audio.currentTime;
                updateWordLighting(curTime);

                if (!audio.paused && !audio.ended) {
                    teleprompterAnimFrame = requestAnimationFrame(syncFrame);
                }
            }
            teleprompterAnimFrame = requestAnimationFrame(syncFrame);
        }

        audio.onloadedmetadata = () => {
            if (audio.duration && !isNaN(audio.duration) && audio.duration > 0.5) {
                teleprompterLines = prepareTeleprompterLines(cleanText, audio.duration);
            }
        };

        audio.onplay = () => {
            isAstraSpeaking = true;
            eye.setState('speaking');
            startSyncLoop();
        };

        audio.onended = () => {
            stopTeleprompter();
            isAstraSpeaking = false;
            voiceBtn.classList.remove('speaking');
            if (voiceSpeakingIndicator) voiceSpeakingIndicator.style.display = 'none';
            eye.setState('idle');
            renderTeleprompterCompleted(promptText, rawAnswerText);
        };

        audio.onerror = () => {
            console.debug('Audio stream failed in browser, dispatching to desktop PipeWire/MPV directly');
            fetch('/api/tts/system_play', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text: cleanText })
            }).catch(() => {});
            startClockFallback(promptText, rawAnswerText, cleanText, estimatedDuration);
        };

        const playPromise = audio.play();
        if (playPromise !== undefined) {
            playPromise.catch(() => {
                console.debug('Autoplay restricted in browser, dispatching to desktop PipeWire/MPV directly');
                fetch('/api/tts/system_play', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ text: cleanText })
                }).catch(() => {});
                startClockFallback(promptText, rawAnswerText, cleanText, estimatedDuration);
            });
        }
    }

    function startClockFallback(promptText, rawAnswerText, cleanText, durationSeconds) {
        const teleprompterLines = prepareTeleprompterLines(cleanText, durationSeconds);
        const startTime = performance.now();

        function clockStep() {
            if (!isAstraSpeaking) return;
            const elapsed = (performance.now() - startTime) / 1000;

            if (elapsed >= durationSeconds) {
                stopTeleprompter();
                isAstraSpeaking = false;
                voiceBtn.classList.remove('speaking');
                if (voiceSpeakingIndicator) voiceSpeakingIndicator.style.display = 'none';
                eye.setState('idle');
                renderTeleprompterCompleted(promptText, rawAnswerText);
                return;
            }

            let activeWordObj = null;
            let activeLIdx = 0;

            for (let l = 0; l < teleprompterLines.length; l++) {
                const line = teleprompterLines[l];
                for (let w = 0; w < line.words.length; w++) {
                    const wObj = line.words[w];
                    if (elapsed >= wObj.startTime && elapsed <= wObj.endTime) {
                        activeWordObj = wObj;
                        activeLIdx = l;
                        break;
                    }
                    if (elapsed > wObj.endTime) {
                        activeLIdx = l;
                    }
                }
                if (activeWordObj) break;
            }

            const currentLine = teleprompterLines[activeLIdx];
            const speakingLineContainer = document.getElementById('speaking-line-container');
            const lineCounter = document.getElementById('line-counter');

            if (lineCounter) {
                lineCounter.textContent = `LINE ${activeLIdx + 1} OF ${teleprompterLines.length}`;
            }

            if (speakingLineContainer && speakingLineContainer.getAttribute('data-line') !== String(activeLIdx)) {
                speakingLineContainer.setAttribute('data-line', String(activeLIdx));
                speakingLineContainer.innerHTML = currentLine.words.map((w) =>
                    `<span class="teleprompter-word" id="tp-word-${w.globalIndex}">${escapeHtml(w.word)}</span>`
                ).join(' ');
            }

            if (currentLine) {
                currentLine.words.forEach(wObj => {
                    const el = document.getElementById(`tp-word-${wObj.globalIndex}`);
                    if (!el) return;
                    if (activeWordObj && wObj.globalIndex === activeWordObj.globalIndex) {
                        el.className = 'teleprompter-word active-word';
                    } else if (elapsed >= wObj.endTime) {
                        el.className = 'teleprompter-word spoken';
                    } else {
                        el.className = 'teleprompter-word';
                    }
                });
            }

            teleprompterAnimFrame = requestAnimationFrame(clockStep);
        }

        teleprompterAnimFrame = requestAnimationFrame(clockStep);
    }

    // ============================================================
    // ASYNC EVENT BUS (SSE) INTEGRATION
    // ============================================================
    function connectEventStream() {
        if (sseSource) {
            sseSource.close();
        }

        sseSource = new EventSource('/api/events');

        sseSource.onopen = () => {
            eventPill.classList.add('online');
            eventPill.classList.remove('offline');
            eventStatusText.textContent = 'BUS: CONNECTED';
        };

        sseSource.onmessage = (e) => {
            try {
                const event = JSON.parse(e.data);
                handleAstraEvent(event);
            } catch (err) {
                console.debug('SSE parse error:', err);
            }
        };

        sseSource.onerror = () => {
            eventPill.classList.remove('online');
            eventPill.classList.add('offline');
            eventStatusText.textContent = 'BUS: RECONNECTING';
        };
    }

    function handleAstraEvent(event) {
        const type = event.event_type;
        const data = event.data || {};

        switch (type) {
            case 'input.received':
                eye.setState('thinking');
                showResponseBox();
                break;

            case 'brain.intent.parsed':
                if (responseDomain) {
                    responseDomain.textContent = (data.domain || 'GENERAL').toUpperCase();
                }
                break;

            case 'brain.plan.created':
                renderPlanTasks(data.tasks || []);
                break;

            case 'security.challenge':
                eye.setState('warning');
                showSecurityChallenge(data);
                break;

            case 'security.resolved':
                hideSecurityChallenge();
                eye.setState('executing');
                break;

            case 'capability.task.started':
                eye.setState('executing');
                updateTaskStatus(data.task_id, 'running');
                break;

            case 'capability.task.completed':
                updateTaskStatus(data.task_id, 'success', data.data);
                eye.setState('idle');
                break;

            case 'capability.task.failed':
                updateTaskStatus(data.task_id, 'failed', data.error);
                eye.setState('idle');
                break;

            case 'brain.llm.token':
                eye.setState('thinking');
                break;

            case 'brain.llm.response':
                eye.setState('idle');
                if (isVoiceModeActive && !hasSpokenForFlight && lastActivePrompt) {
                    hasSpokenForFlight = true;
                    saveHistoryEntry(lastActivePrompt, data.response, 'GENERAL');
                    executeTeleprompterSpeech(lastActivePrompt, data.response);
                }
                break;

            default:
                break;
        }
    }

    function showResponseBox() {
        if (responseContainer) {
            responseContainer.classList.remove('hidden');
        }
    }

    function renderPlanTasks(tasks) {
        if (!taskProgressList) return;
        taskProgressList.innerHTML = '';
        tasks.forEach(t => {
            const item = document.createElement('div');
            item.className = 'task-item';
            item.id = `task-${t.task_id}`;
            item.innerHTML = `
                <span>◈ ${escapeHtml(t.capability)}.${escapeHtml(t.action)} [${t.level}]</span>
                <span class="task-badge">PENDING</span>
            `;
            taskProgressList.appendChild(item);
        });
    }

    function updateTaskStatus(taskId, status, details = null) {
        const item = document.getElementById(`task-${taskId}`);
        if (!item) return;

        item.classList.remove('success', 'failed');
        const badge = item.querySelector('.task-badge');

        if (status === 'running') {
            badge.textContent = 'RUNNING';
            badge.style.color = '#00f0ff';
        } else if (status === 'success') {
            item.classList.add('success');
            badge.textContent = 'SUCCESS';
            badge.style.color = '#00ff88';
        } else if (status === 'failed') {
            item.classList.add('failed');
            badge.textContent = 'FAILED';
            badge.style.color = '#ff3355';
        }
    }

    // Level 2 Security Challenge Modal
    function showSecurityChallenge(data) {
        currentPendingChallengeId = data.request_id;
        securityDesc.textContent = data.description || 'Level 2 clearance required.';
        securityActionName.textContent = `${data.capability}.${data.action}`;
        securityReqId.textContent = `CHALLENGE ID: ${data.request_id}`;
        securityModal.classList.remove('hidden');
    }

    function hideSecurityChallenge() {
        securityModal.classList.add('hidden');
        currentPendingChallengeId = null;
    }

    async function resolveSecurity(approved) {
        if (!currentPendingChallengeId) return;
        const reqId = currentPendingChallengeId;
        hideSecurityChallenge();

        try {
            await fetch('/api/confirm', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ request_id: reqId, approved: approved })
            });
        } catch (err) {
            console.error('Error resolving security challenge:', err);
        }
    }

    approveBtn.addEventListener('click', () => resolveSecurity(true));
    denyBtn.addEventListener('click', () => resolveSecurity(false));

    // ============================================================
    // ASYNCHRONOUS REQUEST EXECUTION
    // ============================================================
    async function executePrompt(promptText) {
        const text = (promptText || '').trim();
        if (!text) return;

        currentFlightId++;
        const thisFlight = currentFlightId;
        hasSpokenForFlight = false;
        lastActivePrompt = text;

        primeSpeechAudio();
        userInput.value = '';
        eye.setState('thinking');
        showResponseBox();

        // Render teleprompter shell with prompt and active line waiting
        responseBody.innerHTML = `
            <div class="kinetic-teleprompter">
                <div class="teleprompter-user-query">
                    <span class="query-label">◈ PROMPT:</span>
                    <span class="query-text">"${escapeHtml(text)}"</span>
                </div>
                <div class="teleprompter-stage">
                    <div class="active-speaking-line" id="speaking-line-container">
                        <span class="teleprompter-word active-word">Reasoning...</span>
                    </div>
                </div>
                <div class="teleprompter-footer">
                    <span style="color:#7dd3fc; font-weight:600;">PROCESSING REQUEST</span>
                    <button type="button" class="view-history-link" id="prompting-history-btn">📜 Full History</button>
                </div>
            </div>
        `;
        document.getElementById('prompting-history-btn')?.addEventListener('click', openHistory);

        if (taskProgressList) taskProgressList.innerHTML = '';
        sessionStorage.setItem('astra_last_prompt', text);

        try {
            const resp = await fetch('/api/run', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ query: text })
            });
            const data = await resp.json();

            if (thisFlight !== currentFlightId) return;

            let finalReply = '';
            if (data.ai_response && data.ai_response.trim()) {
                finalReply = data.ai_response;
            } else if (data.task_results && data.task_results.length > 0) {
                let resText = `◈ Action: ${data.domain}.${data.action}\n`;
                data.task_results.forEach(tr => {
                    resText += `Status: ${tr.status}\n`;
                    if (tr.data) resText += `${JSON.stringify(tr.data, null, 2)}\n`;
                    if (tr.error) resText += `Error: ${tr.error}\n`;
                });
                finalReply = resText;
            } else {
                finalReply = `Processed: ${text}`;
            }

            sessionStorage.setItem('astra_last_response', finalReply);
            lastSpokenResponse = finalReply;

            // Save to full conversation history archive
            saveHistoryEntry(text, finalReply, data.domain || 'GENERAL', data.model_used || 'Astra Brain');

            eye.setState('idle');

            // Launch Synchronous Word-by-Word Voice Teleprompter!
            if (!hasSpokenForFlight) {
                hasSpokenForFlight = true;
                executeTeleprompterSpeech(text, finalReply);
            }
        } catch (err) {
            if (thisFlight !== currentFlightId) return;
            const stage = document.getElementById('speaking-line-container');
            if (stage) {
                stage.innerHTML = `<span style="color:#ff3355;">Error: ${escapeHtml(err.message)}</span>`;
            }
            eye.setState('idle');
        }
    }

    // Form submission handlers: strictly prevent any native page reloads
    commandForm.addEventListener('submit', (e) => {
        e.preventDefault();
        executePrompt(userInput.value);
        return false;
    });

    if (sendBtn) {
        sendBtn.addEventListener('click', (e) => {
            e.preventDefault();
            executePrompt(userInput.value);
        });
    }

    userInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            executePrompt(userInput.value);
        }
    });

    // Quick Action Chips
    document.querySelectorAll('.chip').forEach(chip => {
        chip.addEventListener('click', (e) => {
            e.preventDefault();
            const cmd = chip.getAttribute('data-cmd');
            if (cmd) {
                primeSpeechAudio();
                executePrompt(cmd);
            }
        });
    });

    // Voice recognition (STT)
    function startVoiceListening() {
        if (isListeningSpeech || isAstraSpeaking) return;

        const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (SpeechRecognition) {
            try {
                if (currentSpeechRecognition) {
                    try { currentSpeechRecognition.abort(); } catch (_) {}
                }

                const recognition = new SpeechRecognition();
                recognition.lang = 'en-US';
                recognition.interimResults = true;
                recognition.continuous = false;

                recognition.onstart = () => {
                    isListeningSpeech = true;
                    voiceBtn.classList.add('recording');
                    eye.setState('listening');
                    if (voiceListeningIndicator) voiceListeningIndicator.style.display = 'inline';
                    if (voiceSpeakingIndicator) voiceSpeakingIndicator.style.display = 'none';
                    userInput.placeholder = "Listening... Speak your command or question now";
                };

                recognition.onresult = (event) => {
                    let transcript = '';
                    for (let i = event.resultIndex; i < event.results.length; i++) {
                        transcript += event.results[i][0].transcript;
                    }
                    userInput.value = transcript;
                    if (event.results[0].isFinal) {
                        recognition.stop();
                        stopVoiceListening();
                        executePrompt(transcript);
                    }
                };

                recognition.onerror = () => {
                    stopVoiceListening();
                };

                recognition.onend = () => {
                    stopVoiceListening();
                };

                currentSpeechRecognition = recognition;
                recognition.start();
                return;
            } catch (err) {
                console.debug('SpeechRecognition failed to start:', err);
            }
        }

        startMediaFallback();
    }

    function stopVoiceListening() {
        isListeningSpeech = false;
        voiceBtn.classList.remove('recording');
        if (voiceListeningIndicator) voiceListeningIndicator.style.display = 'none';
        userInput.placeholder = "Direct Astra: 'open browser', 'git status', 'write file'...";
        if (eye.state === 'listening') {
            eye.setState('idle');
        }
    }

    function startMediaFallback() {
        if (!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia)) {
            notifyVoiceError('VOICE INPUT NOT SUPPORTED IN THIS BROWSER');
            return;
        }

        navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
            isListeningSpeech = true;
            voiceBtn.classList.add('recording');
            eye.setState('listening');
            if (voiceListeningIndicator) voiceListeningIndicator.style.display = 'inline';
            userInput.placeholder = "Voice recording active... Click mic to stop and process";

            const mediaRecorder = pickRecorder(stream);
            const audioChunks = [];

            mediaRecorder.ondataavailable = (event) => {
                if (event.data && event.data.size > 0) audioChunks.push(event.data);
            };

            mediaRecorder.onstop = () => {
                stream.getTracks().forEach(t => t.stop());
                voiceBtn.removeEventListener('click', stopHandler);
                stopVoiceListening();

                const blob = new Blob(audioChunks, { type: mediaRecorder.mimeType || 'audio/webm' });
                if (!blob.size) {
                    notifyVoiceError('NO AUDIO CAPTURED - TRY AGAIN');
                    eye.setState('idle');
                    return;
                }
                transcribeVoiceBlob(blob);
            };

            const stopHandler = () => {
                if (mediaRecorder.state !== 'inactive') mediaRecorder.stop();
            };

            setTimeout(() => {
                voiceBtn.addEventListener('click', stopHandler, { once: true });
            }, 200);

            mediaRecorder.start();
        }).catch(() => {
            stopVoiceListening();
            notifyVoiceError('MIC ACCESS REQUIRED FOR VOICE');
        });
    }

    function pickRecorder(stream) {
        const preferred = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus'];
        if (window.MediaRecorder && MediaRecorder.isTypeSupported) {
            for (const type of preferred) {
                if (MediaRecorder.isTypeSupported(type)) {
                    return new MediaRecorder(stream, { mimeType: type });
                }
            }
        }
        return new MediaRecorder(stream);
    }

    function notifyVoiceError(message) {
        const eyeState = document.getElementById('eye-state-label');
        if (eyeState) {
            eyeState.textContent = message;
            setTimeout(() => { eyeState.textContent = "STATE: IDLE"; }, 4000);
        }
    }

    async function transcribeVoiceBlob(blob) {
        eye.setState('thinking');
        userInput.placeholder = "Transcribing voice...";
        try {
            const resp = await fetch('/api/stt', {
                method: 'POST',
                headers: { 'Content-Type': blob.type || 'audio/webm' },
                body: blob
            });
            const data = await resp.json().catch(() => ({}));
            userInput.placeholder = "Direct Astra: 'open browser', 'git status', 'write file'...";

            if (!resp.ok || data.error) {
                const reason = data.error ? String(data.error) : 'VOICE TRANSCRIPTION FAILED';
                notifyVoiceError(reason.slice(0, 60).toUpperCase());
                eye.setState('idle');
                return;
            }

            const transcript = (data.transcript || '').trim();
            if (!transcript) {
                notifyVoiceError('NO SPEECH DETECTED - TRY AGAIN');
                eye.setState('idle');
                return;
            }

            executePrompt(transcript);
        } catch (err) {
            console.debug('Voice transcription request failed:', err);
            notifyVoiceError('VOICE TRANSCRIPTION FAILED');
            eye.setState('idle');
        }
    }

    // Toggle Voice Mode
    if (voiceModeToggle) {
        voiceModeToggle.addEventListener('click', (e) => {
            e.preventDefault();
            primeSpeechAudio();
            isVoiceModeActive = !isVoiceModeActive;
            if (isVoiceModeActive) {
                voiceModeToggle.classList.add('active');
                if (voiceModeLabel) voiceModeLabel.textContent = 'VOICE: ON';
                executeTeleprompterSpeech("Voice Mode", "Voice mode activated. What would you like to explore?");
            } else {
                voiceModeToggle.classList.remove('active');
                if (voiceModeLabel) voiceModeLabel.textContent = 'VOICE: OFF';
                stopTeleprompter();
                stopVoiceListening();
                eye.setState('idle');
            }
        });
    }

    // Manual Replay / Read Aloud button on response card
    if (speakResponseBtn) {
        speakResponseBtn.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            primeSpeechAudio();
            if (isAstraSpeaking) {
                stopTeleprompter();
                isAstraSpeaking = false;
                voiceBtn.classList.remove('speaking');
                if (voiceSpeakingIndicator) voiceSpeakingIndicator.style.display = 'none';
                eye.setState('idle');
            } else {
                const prompt = lastActivePrompt || "Astra Response";
                const textToSpeak = lastSpokenResponse || "Astra is online and ready.";
                executeTeleprompterSpeech(prompt, textToSpeak);
            }
        });
    }

    // Mic button click
    voiceBtn.addEventListener('click', (e) => {
        e.preventDefault();
        primeSpeechAudio();
        if (isListeningSpeech) {
            stopVoiceListening();
        } else {
            startVoiceListening();
        }
    });

    // ============================================================
    // LLM STATUS CHECK & API KEY MODAL
    // ============================================================
    async function checkLLMStatus() {
        try {
            const res = await fetch('/api/llm/status');
            const data = await res.json();
            const prov = (data.provider || 'ollama').toUpperCase();

            if (data.has_api_key && data.online) {
                llmPill.classList.add('online');
                llmPill.classList.remove('offline');
                llmStatusText.textContent = `⚡ ${prov}: READY [${data.configured_model}]`;
                llmPill.title = `Active Cloud Provider: ${prov} (${data.configured_model}). Click to configure API Key.`;
            } else if (data.online && data.model_ready) {
                llmPill.classList.add('online');
                llmPill.classList.remove('offline');
                llmStatusText.textContent = `⚡ OLLAMA: READY [${data.configured_model}]`;
                llmPill.title = `Running local GPU/CPU model: ${data.configured_model}. Click to set API Key.`;
            } else if (data.online) {
                llmPill.classList.add('offline');
                llmPill.classList.remove('online');
                llmStatusText.textContent = `⚡ LLM: LOADING [${data.configured_model}]...`;
            } else {
                llmPill.classList.remove('online');
                llmPill.classList.add('offline');
                llmStatusText.textContent = `⚡ LLM: SET API KEY`;
                llmPill.title = `No model active. Click to paste a Groq, OpenAI, or Gemini key!`;
            }
        } catch (e) {
            llmPill.classList.add('offline');
            llmStatusText.textContent = `⚡ LLM: OFFLINE`;
        }
    }

    setInterval(checkLLMStatus, 6000);

    // API Key Settings Modal Interactions
    if (llmPill && apiKeyModal) {
        llmPill.addEventListener('click', () => {
            apiKeyModal.classList.remove('hidden');
            apiKeyInput.focus();
        });
    }

    if (closeApiModalBtn && apiKeyModal) {
        closeApiModalBtn.addEventListener('click', () => {
            apiKeyModal.classList.add('hidden');
        });
    }

    if (saveApiKeyBtn) {
        saveApiKeyBtn.addEventListener('click', async () => {
            const key = (apiKeyInput.value || '').trim();
            if (!key) {
                alert('Please enter an API key, or click "USE LOCAL OLLAMA".');
                return;
            }
            saveApiKeyBtn.textContent = 'ACTIVATING...';
            try {
                const res = await fetch('/api/settings/api_key', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ api_key: key })
                });
                const data = await res.json();
                if (data.status === 'saved') {
                    apiKeyModal.classList.add('hidden');
                    apiKeyInput.value = '';
                    await checkLLMStatus();
                    const stage = document.getElementById('speaking-line-container');
                    if (stage) {
                        stage.innerHTML = `<span style="color:#00ff88; font-size:0.95rem;">✓ ${data.provider.toUpperCase()} API Key activated with model '${data.model}'! Instant sub-second responses enabled.</span>`;
                    }
                }
            } catch (err) {
                alert('Error activating API key: ' + err.message);
            } finally {
                saveApiKeyBtn.textContent = 'SAVE & ACTIVATE';
            }
        });
    }

    if (clearApiKeyBtn) {
        clearApiKeyBtn.addEventListener('click', async () => {
            clearApiKeyBtn.textContent = 'SWITCHING...';
            try {
                await fetch('/api/settings/api_key', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ api_key: '' })
                });
                apiKeyModal.classList.add('hidden');
                apiKeyInput.value = '';
                await checkLLMStatus();
                const stage = document.getElementById('speaking-line-container');
                if (stage) {
                    stage.innerHTML = `<span style="color:#00f0ff; font-size:0.95rem;">✓ Switched to local Ollama (AMD Radeon Vulkan iGPU).</span>`;
                }
            } catch (err) {
                alert('Error switching to Ollama: ' + err.message);
            } finally {
                clearApiKeyBtn.textContent = 'USE LOCAL OLLAMA';
            }
        });
    }

    // Memory Inspector Drawer
    memoryToggleBtn.addEventListener('click', async (e) => {
        e.preventDefault();
        memoryDrawer.classList.toggle('hidden');
        if (!memoryDrawer.classList.contains('hidden')) {
            loadMemoryRecords();
        }
    });

    closeMemoryBtn.addEventListener('click', (e) => {
        e.preventDefault();
        memoryDrawer.classList.add('hidden');
    });

    async function loadMemoryRecords() {
        memoryItemsList.innerHTML = '<p class="placeholder-text">Loading memories...</p>';
        try {
            const res = await fetch('/api/memory');
            const data = await res.json();
            const items = data.memories || [];
            if (items.length === 0) {
                memoryItemsList.innerHTML = '<p class="placeholder-text">No memory records stored yet.</p>';
                return;
            }

            memoryItemsList.innerHTML = '';
            items.forEach(m => {
                const el = document.createElement('div');
                el.className = 'mem-item';
                el.innerHTML = `
                    <div class="mem-key">[${m.category.toUpperCase()}] ${escapeHtml(m.key)}</div>
                    <div class="mem-content">${escapeHtml(typeof m.content === 'object' ? JSON.stringify(m.content) : String(m.content))}</div>
                `;
                memoryItemsList.appendChild(el);
            });
        } catch (err) {
            memoryItemsList.innerHTML = `<p class="placeholder-text" style="color:#ff3355;">Failed to load memories.</p>`;
        }
    }

    closeResponseBtn.addEventListener('click', (e) => {
        e.preventDefault();
        responseContainer.classList.add('hidden');
    });

    // Keyboard Shortcuts (Escape to close modals/drawers)
    let hudVisible = true;
    window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            if (apiKeyModal && !apiKeyModal.classList.contains('hidden')) {
                apiKeyModal.classList.add('hidden');
                return;
            }
            if (historyDrawer && !historyDrawer.classList.contains('hidden')) {
                historyDrawer.classList.add('hidden');
                return;
            }
            if (memoryDrawer && !memoryDrawer.classList.contains('hidden')) {
                memoryDrawer.classList.add('hidden');
                return;
            }
            hudVisible = !hudVisible;
            document.getElementById('top-hud').style.display = hudVisible ? 'flex' : 'none';
        }
    });

    function escapeHtml(str) {
        if (!str) return '';
        return String(str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }

    // Initial startup sequence
    connectEventStream();
    checkLLMStatus();
});
