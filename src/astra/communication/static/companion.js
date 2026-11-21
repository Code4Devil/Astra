/**
 * Astra Floating AI Companion — Core Client Controller
 * Pixel-Perfect Match with User Reference Image 2
 * Compact Pill Identity, Zero-Popout Inline Teleprompter, Push-to-Talk (Hold Right Ctrl)
 */

(function () {
    'use strict';

    // Elements
    const root = document.getElementById('companion-root');
    const avatarCard = document.getElementById('avatar-card');
    const eyeLeft = document.getElementById('eye-left');
    const eyeRight = document.getElementById('eye-right');
    const closeBtn = document.getElementById('close-widget-btn');

    // Action Controls
    const btnCommand = document.getElementById('btn-mode-command');
    const btnDictate = document.getElementById('btn-mode-dictate');
    const btnRead = document.getElementById('btn-mode-read');
    const btnDrawer = document.getElementById('btn-toggle-drawer');
    const btnToggleOnlyS = document.getElementById('btn-toggle-only-s');
    const drawerOnlySInput = document.getElementById('drawer-only-s-input');

    // Dock Status & Stream Text
    const dockAudioBars = document.getElementById('dock-audio-bars');
    const dockSpeechStream = document.getElementById('dock-speech-stream');
    const dockStreamText = document.getElementById('dock-stream-text');
    const dockDots = document.getElementById('dock-dots');
    const btnCopyResponse = document.getElementById('btn-copy-response');

    // Quick Prompt Deck
    const promptDeck = document.getElementById('prompt-deck');
    const companionForm = document.getElementById('companion-form');
    const companionInput = document.getElementById('companion-input');

    // State Variables
    let currentMode = 'command'; // 'command' | 'dictate' | 'read'
    let isListening = false;
    let isSpeaking = false;
    let isThinking = false;
    let resetTimer = null;
    let isOnlyS = localStorage.getItem('astra_only_s') === 'true';
    let currentResponseText = '';

    // --------------------------------------------------------------------------
    // 1. Default Ambient Status ("Ready to serve.")
    // --------------------------------------------------------------------------
    const DEFAULT_STATUS = 'Ready to serve.';
    dockStreamText.textContent = DEFAULT_STATUS;

    // --------------------------------------------------------------------------
    // 2. Wayland Dynamic Window Resizing Bridge
    // --------------------------------------------------------------------------
    let lastSentW = 0;
    let lastSentH = 0;

    function sendWindowResize() {
        if (!window.webkit || !window.webkit.messageHandlers || !window.webkit.messageHandlers.astra) {
            return;
        }
        const rect = root.getBoundingClientRect();
        const w = Math.max(310, Math.ceil(rect.width) + 16);
        const h = Math.max(82, Math.ceil(rect.height) + 16);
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
        const ro = new ResizeObserver(() => {
            sendWindowResize();
        });
        ro.observe(root);
        ro.observe(avatarCard);
    }

    avatarCard.addEventListener('transitionend', () => {
        sendWindowResize();
    });

    // --------------------------------------------------------------------------
    // 3. Eye State Animations & Blinking
    // --------------------------------------------------------------------------
    function setEyeState(state) {
        eyeLeft.classList.remove('speaking', 'listening', 'thinking');
        eyeRight.classList.remove('speaking', 'listening', 'thinking');
        avatarCard.classList.remove('speaking');

        if (state && state !== 'idle') {
            eyeLeft.classList.add(state);
            eyeRight.classList.add(state);
            if (state === 'speaking') {
                avatarCard.classList.add('speaking');
            }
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

    // Gaze cursor tracking
    window.addEventListener('mousemove', (e) => {
        if (isThinking || isSpeaking) return;
        const rect = avatarCard.getBoundingClientRect();
        const centerX = rect.left + rect.width / 2;
        const centerY = rect.top + rect.height / 2;
        const dx = (e.clientX - centerX) / (window.innerWidth / 2);
        const dy = (e.clientY - centerY) / (window.innerHeight / 2);
        const moveX = Math.max(-3, Math.min(3, dx * 3));
        const moveY = Math.max(-2, Math.min(2, dy * 2));

        eyeLeft.style.transform = `translate(${moveX}px, ${moveY}px)`;
        eyeRight.style.transform = `translate(${moveX}px, ${moveY}px)`;
    });

    // --------------------------------------------------------------------------
    // 4. Mode Switching (Command, Dictation, Read Aloud)
    // --------------------------------------------------------------------------
    async function setMode(mode) {
        currentMode = mode;
        avatarCard.setAttribute('data-mode', mode);

        btnCommand.classList.toggle('active', mode === 'command');
        btnDictate.classList.toggle('active', mode === 'dictate');
        btnRead.classList.toggle('active', mode === 'read');

        try {
            await fetch('/api/mode', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mode: mode })
            });
        } catch (e) { }

        // If Read Aloud clicked directly, trigger reading
        if (mode === 'read') {
            triggerReadAloud();
        }
    }

    btnCommand.addEventListener('click', () => setMode('command'));
    btnDictate.addEventListener('click', () => setMode('dictate'));
    btnRead.addEventListener('click', () => setMode('read'));

    // Toggle drawer with chevron (⌵)
    btnDrawer.addEventListener('click', () => {
        promptDeck.classList.toggle('hidden');
        if (!promptDeck.classList.contains('hidden')) {
            companionInput.focus();
        }
        notifyWindowResize();
    });

    // Quick chips in drawer
    document.querySelectorAll('.mini-chip').forEach(chip => {
        chip.addEventListener('click', () => {
            const cmd = chip.getAttribute('data-cmd');
            if (cmd) {
                promptDeck.classList.add('hidden');
                notifyWindowResize();
                executeCommand(cmd);
            }
        });
    });

    // --------------------------------------------------------------------------
    // 5. Option 3: Read Aloud Mode (Read active app text aloud)
    // --------------------------------------------------------------------------
    async function triggerReadAloud() {
        setEyeState('thinking');
        showInlineSpeech("Reading text...");
        try {
            const res = await fetch('/api/action/read_active_text');
            const data = await res.json();
            const textToRead = (data.text || '').trim();

            if (!textToRead) {
                showInlineSpeech("No text selected");
                setEyeState('idle');
                scheduleDefaultReset(3000);
                return;
            }

            await streamAndSpeak(textToRead);
        } catch (err) {
            showInlineSpeech("Could not read text");
            setEyeState('idle');
            scheduleDefaultReset(3000);
        }
    }

    // --------------------------------------------------------------------------
    // 6. Option 1: Execute Command / Prompt (Inline Display, No Popouts)
    // --------------------------------------------------------------------------
    async function executeCommand(query) {
        if (!query || !query.trim()) return;
        setEyeState('thinking');
        showInlineSpeech("Thinking...");

        try {
            const res = await fetch('/api/run', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ query: query.trim() })
            });

            const data = await res.json();
            const reply = data.ai_response || data.response || data.result || data.message || "Done.";

            // Stream and speak response strictly inline
            await streamAndSpeak(reply);
        } catch (err) {
            showInlineSpeech("Error running command");
            setEyeState('idle');
            scheduleDefaultReset(3000);
        }
    }

    // Form submit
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
    // 7. Dynamic Expanding Inline Answer & Neural Speech
    // --------------------------------------------------------------------------
    function formatBubbleContent(text) {
        if (!text) return '';
        const escaped = text
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;');
        return escaped.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
    }

    function setBubbleAnswer(text) {
        if (resetTimer) clearTimeout(resetTimer);
        currentResponseText = text;
        dockAudioBars.classList.add('hidden');
        dockDots.classList.remove('hidden');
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
            avatarCard.classList.add('expanded-xlarge'); // 660px wide for long answers
        } else if (text.length > 100) {
            avatarCard.classList.add('expanded-large'); // 580px wide
        } else if (text.length > 35) {
            avatarCard.classList.add('expanded-medium'); // 480px wide
        } else {
            avatarCard.classList.add('active-stream'); // 380px wide
        }
        notifyWindowResize();
    }

    async function streamAndSpeak(text, knownDuration) {
        if (!text) return;
        if (resetTimer) clearTimeout(resetTimer);

        setEyeState('speaking');
        setBubbleAnswer(text);

        // Calculate speech duration
        const words = text.split(/\s+/).filter(Boolean);
        let durationSec = knownDuration || Math.max(1.8, words.length * 0.36);

        // Synthesize & play neural speech if duration not provided by PTT backend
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

        // Keep eyes in speaking mode during audio duration
        await new Promise(r => setTimeout(r, Math.max(800, durationSec * 1000)));

        // When speech finishes, return eyes to idle
        setEyeState('idle');

        // Keep answer visible for 18 seconds before returning to default status
        scheduleDefaultReset(18000);
    }

    function showInlineSpeech(text) {
        if (resetTimer) clearTimeout(resetTimer);
        dockAudioBars.classList.add('hidden');
        dockDots.classList.remove('hidden');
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
            avatarCard.classList.remove('expanded-medium', 'expanded-large', 'expanded-xlarge', 'active-stream', 'speaking');
            dockAudioBars.classList.add('hidden');
            dockDots.classList.remove('hidden');
            dockStreamText.textContent = DEFAULT_STATUS;
            dockStreamText.removeAttribute('title');
            notifyWindowResize();
        }, delayMs);
    }

    // --------------------------------------------------------------------------
    // 8. Push-to-Talk (Hold Right Ctrl) SSE Event Handlers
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
                            dockAudioBars.classList.remove('hidden');
                            dockDots.classList.add('hidden');
                            dockSpeechStream.classList.remove('hidden');
                            dockStreamText.textContent = 'Recording...';
                            avatarCard.classList.remove('expanded-medium', 'expanded-large', 'expanded-xlarge');
                            avatarCard.classList.add('active-stream');
                            notifyWindowResize();
                        } else if (d.action === 'listening_stop') {
                            isListening = false;
                            if (btnCopyResponse) btnCopyResponse.classList.add('hidden');
                            setEyeState('thinking');
                            dockAudioBars.classList.add('hidden');
                            dockDots.classList.remove('hidden');
                            dockSpeechStream.classList.remove('hidden');
                            dockStreamText.textContent = 'Transcribing...';
                            notifyWindowResize();
                        } else if (d.action === 'dictated') {
                            showInlineSpeech(`Dictated: "${d.typed}"`);
                            setEyeState('idle');
                            scheduleDefaultReset(5000);
                        } else if (d.action === 'reply') {
                            streamAndSpeak(d.response, d.duration);
                        } else if (d.action === 'no_speech') {
                            setEyeState('idle');
                            if (btnCopyResponse) btnCopyResponse.classList.add('hidden');
                            dockAudioBars.classList.add('hidden');
                            dockDots.classList.remove('hidden');
                            dockSpeechStream.classList.remove('hidden');
                            dockStreamText.textContent = DEFAULT_STATUS;
                            dockStreamText.removeAttribute('title');
                            avatarCard.classList.remove('expanded-medium', 'expanded-large', 'expanded-xlarge', 'active-stream');
                            notifyWindowResize();
                        }
                    }
                } catch (err) { }
            };
        } catch (e) { }
    }

    // --------------------------------------------------------------------------
    // 9. Window Dragging, Keyboard & Close Handlers
    // --------------------------------------------------------------------------
    closeBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.astra) {
            window.webkit.messageHandlers.astra.postMessage({ action: 'close' });
        }
    });

    avatarCard.addEventListener('mousedown', (e) => {
        if (e.target.closest('button') || e.target.closest('input')) return;
        if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.astra) {
            window.webkit.messageHandlers.astra.postMessage({ action: 'drag' });
        }
    });

    // Local window key handlers (Hold Right Ctrl)
    let localCtrlDown = false;
    window.addEventListener('keydown', (e) => {
        if (e.code === 'ControlRight' && !localCtrlDown) {
            localCtrlDown = true;
            fetch('/api/hotkey/right_ctrl?state=down', { method: 'POST' }).catch(() => {});
        }
    });
    window.addEventListener('keyup', (e) => {
        if (e.code === 'ControlRight' && localCtrlDown) {
            localCtrlDown = false;
            fetch('/api/hotkey/right_ctrl?state=up', { method: 'POST' }).catch(() => {});
        }
    });

    // --------------------------------------------------------------------------
    // 10. "Only S" Special Caelestia Workspace Toggle & Response Copy Handlers
    // --------------------------------------------------------------------------
    function setOnlySMode(enabled) {
        isOnlyS = !!enabled;
        localStorage.setItem('astra_only_s', isOnlyS ? 'true' : 'false');

        if (btnToggleOnlyS) {
            btnToggleOnlyS.classList.toggle('active', isOnlyS);
            btnToggleOnlyS.title = isOnlyS
                ? 'Only S is ON: Astra is active only on Caelestia workspace (Win + S)'
                : 'Only S is OFF: Astra floats across all workspaces. Click to limit to Win + S';
        }
        if (drawerOnlySInput) {
            drawerOnlySInput.checked = isOnlyS;
        }

        // Notify Wayland compositor via WebKit native bridge
        if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.astra) {
            window.webkit.messageHandlers.astra.postMessage({
                action: 'workspace_mode',
                only_s: isOnlyS
            });
        }

        // Notify server backend API
        fetch('/api/overlay/workspace_mode', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ only_s: isOnlyS })
        }).catch(() => {});
    }

    if (btnToggleOnlyS) {
        btnToggleOnlyS.addEventListener('click', (e) => {
            e.stopPropagation();
            setOnlySMode(!isOnlyS);
        });
    }

    if (drawerOnlySInput) {
        drawerOnlySInput.addEventListener('change', () => {
            setOnlySMode(drawerOnlySInput.checked);
        });
    }

    // Response Copy Button
    if (btnCopyResponse) {
        btnCopyResponse.addEventListener('click', async (e) => {
            e.stopPropagation();
            if (!currentResponseText) return;

            // 1. Browser clipboard API
            try {
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    await navigator.clipboard.writeText(currentResponseText);
                }
            } catch (err) { }

            // 2. WebKit native Wayland wl-copy bridge
            if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.astra) {
                window.webkit.messageHandlers.astra.postMessage({
                    action: 'copy',
                    text: currentResponseText
                });
            }

            // 3. Backend HTTP fallback
            fetch('/api/action/copy_text', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text: currentResponseText })
            }).catch(() => {});

            // Visual feedback
            btnCopyResponse.classList.add('copied');
            const lbl = btnCopyResponse.querySelector('.copy-label');
            if (lbl) lbl.textContent = 'Copied!';
            setTimeout(() => {
                btnCopyResponse.classList.remove('copied');
                if (lbl) lbl.textContent = 'Copy';
            }, 1800);
        });
    }

    // Apply saved "Only S" mode state on startup
    if (isOnlyS) {
        setOnlySMode(true);
    }

    // Connect SSE and notify initial size
    connectEventStream();
    setTimeout(notifyWindowResize, 150);

})();
