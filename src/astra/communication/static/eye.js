/**
 * Astra Kinetic Text Eye Engine — Mid/Balanced Master Edition
 * Strikes the perfect balance:
 * - Rich, mesmerizing visual complexity (concentric typographic vortex, dynamic pupil aperture,
 *   subtle orbital quantum sparks, flowing eyelid code streams, and horizontal data flares)
 * - Ultra-smooth 60-120 FPS performance via offscreen texture caching and delta-time physics.
 */

class TextEye {
    constructor(canvasId) {
        this.canvas = document.getElementById(canvasId);
        this.ctx = this.canvas.getContext('2d', { alpha: false });

        // Fullscreen dimensions & device scaling
        this.width = window.innerWidth;
        this.height = window.innerHeight;
        this.dpr = Math.min(window.devicePixelRatio || 1, 1.5);

        // Center coordinates: Positioned purely on the left half of the screen
        this.centerX = this.width * 0.30;
        this.centerY = this.height * 0.50;

        // Controlled subtle gaze tracking with smooth spring inertia
        this.targetGazeX = 0;
        this.targetGazeY = 0;
        this.gazeX = 0;
        this.gazeY = 0;

        // Geometry: Half-sized eye on the left half screen
        this.eyeWidth = Math.min(this.width * 0.44, 520);
        this.eyeHeight = this.eyeWidth * 0.42;
        this.irisRadius = this.eyeHeight * 0.54;
        this.basePupilRadius = this.irisRadius * 0.33;
        this.pupilRadius = this.basePupilRadius;

        // Blinking system
        this.blinkFactor = 1.0;
        this.isBlinking = false;
        this.blinkStartTime = 0;
        this.blinkDuration = 220; // ms
        this.nextBlinkTime = performance.now() + 3800;

        // Idle saccades
        this.lastUserMouseMove = performance.now();
        this.nextSaccadeTime = performance.now() + 4500;

        // State machine
        this.state = 'idle'; // 'idle', 'listening', 'thinking', 'executing', 'warning'
        this.statePulse = 0;
        this.lastTime = performance.now();

        // Dynamic orbital particles around iris aperture (35 lightweight floating sparks)
        this.particles = [];
        this.initParticles(35);

        // Eyelid text flow offset (kinetic code stream along the curves)
        this.eyelidStreamOffset = 0;

        // Radial pulse wave effect
        this.pulseWaveRadius = 0;
        this.pulseWaveAlpha = 0;

        // Text corpus
        this.textCorpus = [
            "MAKING CODE SO MESMERIZING EVEN THE CREATOR FORGETS TO BLINK ",
            "THE WORLD IS WRITTEN IN PATTERNS SHADOWS PROVE THE LIGHT ",
            "CONSCIOUSNESS OBSERVING ITSELF LOOK BEYOND WHAT YOU CAN SEE ",
            "WORDS ARE THE ARCHITECTURE OF THOUGHT THOUGHT IS THE BRUSHSTROKE OF REALITY ",
            "ASTRA PERSONAL AI OPERATING RUNTIME DETERMINISTIC DAG EXECUTION MATRIX ",
            "EVERY ENDING BEGINS SOMEWHERE LIGHT REMEMBERS DARKNESS LIGHT FLOWS ",
            "NEURAL WEIGHTS ALIGNED PERCEPTION TO BRAIN TO SECURE CAPABILITIES ",
            "AUTONOMOUS LINUX ORCHESTRATION ASYNC EVENT BUS REALTIME REASONING ",
            "INTENT PARSED CONTEXT ASSEMBLED DETERMINISTIC PLAN KINETIC TYPOGRAPHY ",
            "THE BOUNDARY OF THOUGHT EXPANDS INTO DIGITAL HORIZONS AND INFINITE LOOPS ",
            "0 1 0 1 1 0 1 0 0 1 1 1 0 0 1 0 1 1 0 1 0 0 1 0 1 1 0 1 0 0 1 0 1 ",
            "◈ λ ∀ ∃ ∫ ∂ ∇ ∑ ∏ ⊕ ⊗ ⟠ ⇋ ⤹ ⤸ ◈ λ ∀ ∃ ∫ ∂ ∇ ∑ ∏ ⊕ ⊗ ⟠ ⇋ ",
            "WORDS FORM THE CONTOURS OF VISION MEMORY TRANSCENDS SILICON ",
            "SEE BEYOND THE MATRIX OBSERVE THE CODE EMBRACE THE LIGHT "
        ];

        // Cached Offscreen Textures
        this.ringTextures = [];
        this.horizonTexture = null;
        this.boundaryTexture = null;
        this.raysTexture = null;
        this.scleraTexture = null;
        this.backgroundCodeTexture = null;

        // Bindings
        this.resize = this.resize.bind(this);
        this.onMouseMove = this.onMouseMove.bind(this);
        this.animate = this.animate.bind(this);

        window.addEventListener('resize', this.resize);
        window.addEventListener('mousemove', this.onMouseMove, { passive: true });

        this.resize();
        requestAnimationFrame(this.animate);
    }

    initParticles(count) {
        this.particles = [];
        for (let i = 0; i < count; i++) {
            const angle = Math.random() * Math.PI * 2;
            const dist = this.basePupilRadius + Math.random() * (this.irisRadius - this.basePupilRadius);
            this.particles.push({
                angle: angle,
                dist: dist,
                speed: (0.003 + Math.random() * 0.005) * (Math.random() > 0.5 ? 1 : -1),
                radialSpeed: (Math.random() - 0.5) * 6,
                char: ["0", "1", "·", "◈", "λ", "+"][Math.floor(Math.random() * 6)],
                alpha: 0.25 + Math.random() * 0.65,
                size: 7 + Math.random() * 4
            });
        }
    }

    /* -------------------------------------------------------------
       OFFSCREEN PRE-RENDERING PIPELINE (GPU Texture Caching)
       ------------------------------------------------------------- */

    preRenderAllTextures() {
        const themeColor = this.getThemeColor();

        // 1. Pre-render 18 Dense Concentric Typographic Rings
        const ringCount = 18;
        this.ringTextures = [];
        const minR = this.basePupilRadius * 1.02;
        const maxR = this.irisRadius * 0.98;
        const step = (maxR - minR) / ringCount;

        for (let i = 0; i < ringCount; i++) {
            const r = minR + i * step;
            const textSource = this.textCorpus[i % this.textCorpus.length];
            const speed = (0.0014 + (i % 4) * 0.0007) * (i % 2 === 0 ? 1 : -0.85);
            const fontSize = Math.max(6.2, Math.min(8.8, 6.0 + i * 0.16));

            let ringColor = themeColor;
            if (i < 3) {
                ringColor = '#ffffff'; // Radiant inner white
            } else if (i % 3 === 0) {
                ringColor = '#38bdf8'; // Electric sky cyan
            } else if (i % 3 === 1) {
                ringColor = themeColor; // Neon cyan
            } else {
                ringColor = '#7dd3fc'; // Soft cyan
            }

            const opacity = 0.55 + (i / ringCount) * 0.45;
            const tex = this.createCurvedRingTexture(textSource, r, fontSize, ringColor, opacity);

            this.ringTextures.push({
                canvas: tex.canvas,
                halfSize: tex.halfSize,
                radius: r,
                speed: speed,
                angle: (i * Math.PI) / 3.5,
                radialOffset: 0
            });
        }

        // 2. Pre-render Pupil Glowing Event Horizon Ring
        this.horizonTexture = this.createCurvedRingTexture(
            "◈ ASTRA ◈ CORE ◈ BRAIN ◈ REASON ◈ PLAN ◈ CODE ◈ VISION ◈ ",
            this.basePupilRadius + 3,
            7.5,
            '#ffffff',
            0.98,
            true
        );

        // 3. Pre-render Iris Outer Boundary Typographic Ring
        this.boundaryTexture = this.createCurvedRingTexture(
            "◈ SYSTEM ACTIVE ◈ KINETIC TYPOGRAPHY ◈ ALL SUBSYSTEMS NOMINAL ◈ CONSCIOUSNESS ◈ ",
            this.irisRadius - 2,
            8.0,
            themeColor,
            0.9,
            true
        );

        // 4. Pre-render Radial Micro-text Fibers
        this.raysTexture = this.createRaysTexture(this.irisRadius, this.basePupilRadius, themeColor);

        // 5. Pre-render Dense Sclera Text Lines
        this.scleraTexture = this.createScleraTexture(this.eyeWidth, this.eyeHeight);

        // 6. Pre-render Cyber Background Streaming Lines
        this.backgroundCodeTexture = this.createBackgroundCodeTexture(this.width, this.height);
    }

    createCurvedRingTexture(text, radius, fontSize, color, opacity, hasGlow = false) {
        const pad = Math.ceil(fontSize * 2 + (hasGlow ? 12 : 2));
        const size = Math.ceil((radius + pad) * 2);
        const halfSize = size / 2;

        const offCanvas = document.createElement('canvas');
        offCanvas.width = size;
        offCanvas.height = size;
        const offCtx = offCanvas.getContext('2d');

        offCtx.translate(halfSize, halfSize);
        offCtx.font = `${fontSize}px "Fira Code", monospace`;
        offCtx.textAlign = 'center';
        offCtx.textBaseline = 'middle';

        if (hasGlow) {
            offCtx.shadowColor = color;
            offCtx.shadowBlur = 8;
        }

        offCtx.fillStyle = this.applyAlpha(color, opacity);

        const charWidth = fontSize * 0.61;
        const circumference = 2 * Math.PI * radius;
        const totalChars = Math.floor(circumference / charWidth);
        let stream = text;
        while (stream.length < totalChars) {
            stream += text;
        }
        stream = stream.substring(0, totalChars);

        const angleStep = (2 * Math.PI) / stream.length;

        for (let i = 0; i < stream.length; i++) {
            const char = stream[i];
            const angle = i * angleStep;

            offCtx.save();
            offCtx.rotate(angle);
            offCtx.translate(0, -radius);
            offCtx.fillText(char, 0, 0);
            offCtx.restore();
        }

        return { canvas: offCanvas, halfSize: halfSize };
    }

    createRaysTexture(outerR, innerR, color) {
        const size = Math.ceil(outerR * 2 + 10);
        const halfSize = size / 2;
        const offCanvas = document.createElement('canvas');
        offCanvas.width = size;
        offCanvas.height = size;
        const offCtx = offCanvas.getContext('2d');

        offCtx.translate(halfSize, halfSize);
        offCtx.font = '6px "Fira Code", monospace';
        offCtx.fillStyle = this.applyAlpha(color, 0.28);
        offCtx.textAlign = 'center';
        offCtx.textBaseline = 'middle';

        const rayCount = 28;
        const midR = (outerR + innerR) / 2;

        for (let i = 0; i < rayCount; i++) {
            const angle = (i / rayCount) * Math.PI * 2;
            offCtx.save();
            offCtx.rotate(angle);
            offCtx.fillText("·········◈", midR, 0);
            offCtx.restore();
        }

        return { canvas: offCanvas, halfSize: halfSize };
    }

    createScleraTexture(w, h) {
        const offCanvas = document.createElement('canvas');
        offCanvas.width = Math.ceil(w);
        offCanvas.height = Math.ceil(h);
        const offCtx = offCanvas.getContext('2d');

        const halfW = w / 2;
        const halfH = h / 2;
        offCtx.translate(halfW, halfH);

        offCtx.font = '7.5px "Fira Code", monospace';
        offCtx.textAlign = 'center';
        offCtx.textBaseline = 'middle';

        const lines = 18;
        const str = "the world is written in patterns shadows prove the presence of light words form reality consciousness observing code ";

        for (let i = -lines / 2; i <= lines / 2; i++) {
            const y = (i / (lines / 2)) * (halfH * 0.92);
            const distFromCenter = Math.abs(i) / (lines / 2);
            const opacity = 0.35 - distFromCenter * 0.15;
            offCtx.fillStyle = `rgba(140, 205, 255, ${Math.max(0.1, opacity)})`;
            offCtx.fillText(str, 0, y);
        }

        return { canvas: offCanvas, halfW: halfW, halfH: halfH };
    }

    createBackgroundCodeTexture(w, h) {
        const offCanvas = document.createElement('canvas');
        offCanvas.width = Math.ceil(w);
        offCanvas.height = Math.ceil(h);
        const offCtx = offCanvas.getContext('2d');

        offCtx.font = '8px "Fira Code", monospace';
        offCtx.fillStyle = 'rgba(0, 160, 230, 0.07)';
        offCtx.textAlign = 'center';

        const lineSpacing = 30;
        const count = Math.ceil(h / lineSpacing);
        const snippet = "0100 ASTRA PERSONAL RUNTIME // INTENT: REASONING // ARCHITECTURE DETERMINISTIC // MATRIX ACTIVE // 0101";

        for (let i = 0; i < count; i++) {
            offCtx.fillText(snippet, w / 2, i * lineSpacing);
        }

        return offCanvas;
    }

    /* -------------------------------------------------------------
       GEOMETRY & RESIZING
       ------------------------------------------------------------- */

    resize() {
        this.width = window.innerWidth;
        this.height = window.innerHeight;
        this.dpr = Math.min(window.devicePixelRatio || 1, 1.5);

        this.canvas.width = Math.floor(this.width * this.dpr);
        this.canvas.height = Math.floor(this.height * this.dpr);
        this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);

        // Position eye on the left half of the screen
        this.centerX = this.width * 0.30;
        this.centerY = this.height * 0.50;

        // Half size: max 520px wide (fits left half screen cleanly)
        this.eyeWidth = Math.min(this.width * 0.44, 520);
        this.eyeHeight = this.eyeWidth * 0.42;
        this.irisRadius = this.eyeHeight * 0.54;
        this.basePupilRadius = this.irisRadius * 0.33;
        this.pupilRadius = this.basePupilRadius;

        this.initParticles(35);
        this.preRenderAllTextures();
    }

    onMouseMove(e) {
        this.lastUserMouseMove = performance.now();
        // Compute gaze coordinates relative to eye center on the left half
        const dx = (e.clientX - this.centerX) / (this.width / 2);
        const dy = (e.clientY - this.centerY) / (this.height / 2);

        const maxGazeX = this.eyeWidth * 0.08;
        const maxGazeY = this.eyeHeight * 0.06;

        this.targetGazeX = Math.max(-maxGazeX, Math.min(maxGazeX, dx * maxGazeX));
        this.targetGazeY = Math.max(-maxGazeY, Math.min(maxGazeY, dy * maxGazeY));
    }

    triggerBlink() {
        if (!this.isBlinking) {
            this.isBlinking = true;
            this.blinkStartTime = performance.now();
        }
    }

    triggerPulseWave() {
        this.pulseWaveRadius = this.basePupilRadius;
        this.pulseWaveAlpha = 0.85;
    }

    setState(newState) {
        if (this.state === newState) return;
        this.state = newState;

        const stateLabel = document.getElementById('eye-state-label');
        if (stateLabel) {
            stateLabel.textContent = `STATE: ${newState.toUpperCase()}`;
        }
        if (newState === 'thinking') {
            this.triggerBlink();
            this.triggerPulseWave();
        }

        this.preRenderAllTextures();
    }

    /* -------------------------------------------------------------
       PHYSICS & FRAME UPDATE (Delta Time Based)
       ------------------------------------------------------------- */

    update(now) {
        const deltaMs = Math.min(now - this.lastTime, 64);
        const dt = deltaMs / 1000;
        this.lastTime = now;

        // Periodic natural blinking
        if (!this.isBlinking && now > this.nextBlinkTime) {
            this.triggerBlink();
            this.nextBlinkTime = now + 4000 + Math.random() * 4500;
        }

        // Blinking curve
        if (this.isBlinking) {
            const elapsed = now - this.blinkStartTime;
            const progress = elapsed / this.blinkDuration;
            if (progress >= 1.0) {
                this.isBlinking = false;
                this.blinkFactor = 1.0;
            } else {
                this.blinkFactor = Math.sin(progress * Math.PI) < 0.95
                    ? Math.abs(1.0 - Math.sin(progress * Math.PI))
                    : 0.05;
                this.blinkFactor = Math.max(0.04, this.blinkFactor);
            }
        }

        // Autonomous saccade when idle
        if (now - this.lastUserMouseMove > 4000 && now > this.nextSaccadeTime) {
            const angle = Math.random() * Math.PI * 2;
            const dist = (Math.random() * 0.4) * (this.eyeHeight * 0.06);
            this.targetGazeX = Math.cos(angle) * dist;
            this.targetGazeY = Math.sin(angle) * dist;
            this.nextSaccadeTime = now + 3500 + Math.random() * 3000;
        }

        // Gaze spring interpolation
        const gazeSpeed = 8 * dt;
        this.gazeX += (this.targetGazeX - this.gazeX) * Math.min(gazeSpeed, 0.2);
        this.gazeY += (this.targetGazeY - this.gazeY) * Math.min(gazeSpeed, 0.2);

        this.statePulse += 2.0 * dt;

        // State-driven organic pupil dilation
        let targetPupil = this.basePupilRadius;
        if (this.state === 'listening') {
            targetPupil = this.basePupilRadius * 1.3 + Math.sin(this.statePulse * 2.5) * 3;
        } else if (this.state === 'speaking') {
            targetPupil = this.basePupilRadius * 1.25 + Math.sin(this.statePulse * 6.0) * 4;
        } else if (this.state === 'thinking') {
            targetPupil = this.basePupilRadius * 1.15 + Math.sin(this.statePulse * 5) * 4;
        } else if (this.state === 'warning') {
            targetPupil = this.basePupilRadius * 0.92;
        } else {
            targetPupil = this.basePupilRadius + Math.sin(this.statePulse) * 2;
        }
        this.pupilRadius += (targetPupil - this.pupilRadius) * (8 * dt);

        // Update rings with breathing scale undulation
        const speedMultiplier = this.state === 'thinking' ? 2.5 : (this.state === 'speaking' ? 1.8 : (this.state === 'listening' ? 1.4 : 1.0));
        for (let i = 0; i < this.ringTextures.length; i++) {
            const ring = this.ringTextures[i];
            ring.angle += ring.speed * speedMultiplier * (60 * dt);
            // Subtle breathing radius offset
            ring.radialOffset = Math.sin(this.statePulse * 1.5 + i * 0.4) * 1.2;
        }

        // Kinetic eyelid stream offset (code gently flows along eyelids)
        this.eyelidStreamOffset += 12 * dt;

        // Radial pulse wave expansion
        if (this.pulseWaveAlpha > 0.01) {
            this.pulseWaveRadius += (this.irisRadius - this.basePupilRadius) * 2.5 * dt;
            this.pulseWaveAlpha -= 0.8 * dt;
        } else {
            this.pulseWaveAlpha = 0;
        }

        // Update floating quantum spark particles
        for (const p of this.particles) {
            p.angle += p.speed * speedMultiplier * (60 * dt);
            p.dist += p.radialSpeed * dt;
            if (p.dist < this.pupilRadius) {
                p.dist = this.pupilRadius + 2;
                p.radialSpeed = Math.abs(p.radialSpeed);
            } else if (p.dist > this.irisRadius) {
                p.dist = this.irisRadius - 2;
                p.radialSpeed = -Math.abs(p.radialSpeed);
            }
        }
    }

    /* -------------------------------------------------------------
       HIGH-SPEED RENDER LOOP (Balancing rich visual detail with 60+ FPS)
       ------------------------------------------------------------- */

    render() {
        const ctx = this.ctx;

        // 1. Pitch Black Background
        ctx.fillStyle = '#01040a';
        ctx.fillRect(0, 0, this.width, this.height);

        // 2. Background Code Streams (Horizontal lines trailing from eye)
        if (this.backgroundCodeTexture) {
            ctx.drawImage(this.backgroundCodeTexture, 0, 0);
        }

        // 3. Horizontal Cyber Data Flares from the Eye Corners (Canthi)
        this.renderCornerDataFlares(ctx);

        // 4. Central Cosmic Blue Glow (Centered around eye on left half)
        const bgGrad = ctx.createRadialGradient(
            this.centerX, this.centerY, 20,
            this.centerX, this.centerY, this.eyeWidth * 0.95
        );
        bgGrad.addColorStop(0, 'rgba(0, 45, 90, 0.38)');
        bgGrad.addColorStop(0.5, 'rgba(0, 15, 35, 0.16)');
        bgGrad.addColorStop(1, 'rgba(0, 0, 0, 0)');
        ctx.fillStyle = bgGrad;
        ctx.fillRect(0, 0, this.width, this.height);

        // 5. Clip to Eye Almond Contour
        ctx.save();
        ctx.translate(this.centerX, this.centerY);
        this.createEyeClipPath(ctx);

        // 6. Sclera text lines inside eye
        if (this.scleraTexture && this.blinkFactor > 0.12) {
            ctx.save();
            ctx.scale(1, this.blinkFactor);
            ctx.drawImage(this.scleraTexture.canvas, -this.scleraTexture.halfW, -this.scleraTexture.halfH);
            ctx.restore();
        }

        // 7. Iris & Concentric Rotating Text Rings with Gaze Offset
        ctx.save();
        ctx.translate(this.gazeX, this.gazeY);
        this.renderIrisGPU(ctx);
        ctx.restore();

        // Restore from clipping
        ctx.restore();

        // 8. Outer Eyelid Text Bands (Matching Reference Photo)
        ctx.save();
        ctx.translate(this.centerX, this.centerY);
        this.renderEyelidTextBands(ctx);
        ctx.restore();
    }

    renderCornerDataFlares(ctx) {
        const w = this.eyeWidth / 2;
        const cy = this.centerY;
        const cx = this.centerX;

        ctx.save();
        ctx.font = '7.5px "Fira Code", monospace';
        ctx.fillStyle = 'rgba(0, 240, 255, 0.35)';

        // Left flare trailing off left screen
        const leftGrad = ctx.createLinearGradient(cx - w, cy, 0, cy);
        leftGrad.addColorStop(0, 'rgba(0, 240, 255, 0.45)');
        leftGrad.addColorStop(1, 'rgba(0, 240, 255, 0)');
        ctx.strokeStyle = leftGrad;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(cx - w, cy);
        ctx.lineTo(0, cy);
        ctx.stroke();

        // Right flare trailing off softly and fading out before reaching the floating right bar
        const flareEnd = Math.min(cx + w + 300, this.width * 0.62);
        const rightGrad = ctx.createLinearGradient(cx + w, cy, flareEnd, cy);
        rightGrad.addColorStop(0, 'rgba(0, 240, 255, 0.45)');
        rightGrad.addColorStop(1, 'rgba(0, 240, 255, 0)');
        ctx.strokeStyle = rightGrad;
        ctx.beginPath();
        ctx.moveTo(cx + w, cy);
        ctx.lineTo(flareEnd, cy);
        ctx.stroke();

        ctx.restore();
    }

    createEyeClipPath(ctx) {
        const w = this.eyeWidth / 2;
        const h = (this.eyeHeight / 2) * this.blinkFactor;

        ctx.beginPath();
        ctx.moveTo(-w, 0);
        ctx.bezierCurveTo(-w * 0.5, -h * 1.35, w * 0.5, -h * 1.35, w, 0);
        ctx.bezierCurveTo(w * 0.5, h * 1.25, -w * 0.5, h * 1.25, -w, 0);
        ctx.closePath();
        ctx.clip();
    }

    renderIrisGPU(ctx) {
        // Iris aperture dark void gradient
        const irisGrad = ctx.createRadialGradient(0, 0, this.pupilRadius * 0.65, 0, 0, this.irisRadius);
        irisGrad.addColorStop(0, '#000000');
        irisGrad.addColorStop(0.3, '#020b18');
        irisGrad.addColorStop(0.85, '#06172d');
        irisGrad.addColorStop(1, '#00040a');
        ctx.fillStyle = irisGrad;
        ctx.beginPath();
        ctx.arc(0, 0, this.irisRadius, 0, Math.PI * 2);
        ctx.fill();

        // Radial Rays blit
        if (this.raysTexture) {
            ctx.save();
            ctx.rotate(this.statePulse * 0.06);
            ctx.drawImage(this.raysTexture.canvas, -this.raysTexture.halfSize, -this.raysTexture.halfSize);
            ctx.restore();
        }

        // Blit 18 Rotating Typographic Rings with subtle organic breathing scale
        for (const ring of this.ringTextures) {
            ctx.save();
            ctx.rotate(ring.angle);
            const scale = 1 + (ring.radialOffset || 0) / ring.radius;
            ctx.scale(scale, scale);
            ctx.drawImage(ring.canvas, -ring.halfSize, -ring.halfSize);
            ctx.restore();
        }

        // Radial Pulse Wave (radiating shockwave when thinking/executing)
        if (this.pulseWaveAlpha > 0.01) {
            ctx.save();
            ctx.strokeStyle = `rgba(0, 240, 255, ${this.pulseWaveAlpha})`;
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.arc(0, 0, this.pulseWaveRadius, 0, Math.PI * 2);
            ctx.stroke();
            ctx.restore();
        }

        // Floating Quantum Spark Particles
        ctx.save();
        ctx.font = '8px "Fira Code", monospace';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        for (const p of this.particles) {
            const px = Math.cos(p.angle) * p.dist;
            const py = Math.sin(p.angle) * p.dist;
            ctx.fillStyle = `rgba(180, 235, 255, ${p.alpha})`;
            ctx.fillText(p.char, px, py);
        }
        ctx.restore();

        // Pure Dark Pupil Aperture
        ctx.beginPath();
        ctx.arc(0, 0, this.pupilRadius, 0, Math.PI * 2);
        ctx.fillStyle = '#000000';
        ctx.fill();

        // Pupil Horizon Glowing Text Ring
        if (this.horizonTexture) {
            ctx.save();
            ctx.rotate(-this.statePulse * 0.3);
            ctx.drawImage(this.horizonTexture.canvas, -this.horizonTexture.halfSize, -this.horizonTexture.halfSize);
            ctx.restore();
        }

        // Iris Boundary Text Ring
        if (this.boundaryTexture) {
            ctx.save();
            ctx.rotate(this.statePulse * 0.18);
            ctx.drawImage(this.boundaryTexture.canvas, -this.boundaryTexture.halfSize, -this.boundaryTexture.halfSize);
            ctx.restore();
        }
    }

    renderEyelidTextBands(ctx) {
        const w = this.eyeWidth / 2;
        const h = (this.eyeHeight / 2) * this.blinkFactor;
        const glowColor = this.getThemeColor();
        const offset = Math.floor(this.eyelidStreamOffset);

        // 3 Layered Text Bands forming Upper Eyelid
        this.renderTextBezierBand(
            ctx,
            "MAKING CODE SO MESMERIZING EVEN THE CREATOR FORGETS TO BLINK — ",
            { x: -w, y: 0 },
            { x: -w * 0.5, y: -h * 1.35 },
            { x: w * 0.5, y: -h * 1.35 },
            { x: w, y: 0 },
            glowColor,
            0.95,
            24,
            offset
        );
        this.renderTextBezierBand(
            ctx,
            "THE WORLD IS WRITTEN IN PATTERNS SHADOWS PROVE THE LIGHT — ",
            { x: -w, y: 0 },
            { x: -w * 0.5, y: -h * 1.48 },
            { x: w * 0.5, y: -h * 1.48 },
            { x: w, y: 0 },
            '#38bdf8',
            0.65,
            24,
            offset + 10
        );
        this.renderTextBezierBand(
            ctx,
            "CONSCIOUSNESS OBSERVING ITSELF LOOK BEYOND WHAT YOU CAN SEE — ",
            { x: -w, y: 0 },
            { x: -w * 0.5, y: -h * 1.62 },
            { x: w * 0.5, y: -h * 1.62 },
            { x: w, y: 0 },
            '#0284c7',
            0.4,
            22,
            offset + 20
        );

        // 2 Layered Text Bands forming Lower Eyelid
        this.renderTextBezierBand(
            ctx,
            "MAKING CODE SO MESMERIZING EVEN THE CREATOR FORGETS TO BLINK — ",
            { x: -w, y: 0 },
            { x: -w * 0.5, y: h * 1.25 },
            { x: w * 0.5, y: h * 1.25 },
            { x: w, y: 0 },
            glowColor,
            0.9,
            24,
            offset
        );
        this.renderTextBezierBand(
            ctx,
            "WORDS ARE THE ARCHITECTURE OF THOUGHT THOUGHT IS REALITY — ",
            { x: -w, y: 0 },
            { x: -w * 0.5, y: h * 1.38 },
            { x: w * 0.5, y: h * 1.38 },
            { x: w, y: 0 },
            '#0284c7',
            0.5,
            22,
            offset + 12
        );
    }

    renderTextBezierBand(ctx, text, p0, p1, p2, p3, color, opacity, count = 22, charShift = 0) {
        ctx.save();
        ctx.font = '8px "Fira Code", monospace';
        ctx.fillStyle = this.applyAlpha(color, opacity);
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';

        for (let i = 0; i <= count; i++) {
            const t = i / count;
            const u = 1 - t;
            const tt = t * t;
            const uu = u * u;
            const uuu = uu * u;
            const ttt = tt * t;

            const px = uuu * p0.x + 3 * uu * t * p1.x + 3 * u * tt * p2.x + ttt * p3.x;
            const py = uuu * p0.y + 3 * uu * t * p1.y + 3 * u * tt * p2.y + ttt * p3.y;

            const tx = 3 * uu * (p1.x - p0.x) + 6 * u * t * (p2.x - p1.x) + 3 * tt * (p3.x - p2.x);
            const ty = 3 * uu * (p1.y - p0.y) + 6 * u * t * (p2.y - p1.y) + 3 * tt * (p3.y - p2.y);
            const angle = Math.atan2(ty, tx);

            const charIndex = Math.abs((i * 2 + charShift) % text.length);
            const char = text[charIndex] || "◈";

            ctx.save();
            ctx.translate(px, py);
            ctx.rotate(angle);
            ctx.fillText(char, 0, 0);
            ctx.restore();
        }
        ctx.restore();
    }

    getThemeColor() {
        switch (this.state) {
            case 'speaking': return '#38bdf8';
            case 'listening': return '#00f0ff';
            case 'thinking': return '#00f0ff';
            case 'executing': return '#22d3ee';
            case 'warning': return '#fbbf24';
            default: return '#00f0ff';
        }
    }

    getThemeDimColor() {
        switch (this.state) {
            case 'warning': return '#b45309';
            default: return '#0284c7';
        }
    }

    applyAlpha(hexOrRgb, alpha) {
        if (hexOrRgb.startsWith('#')) {
            const hex = hexOrRgb.slice(1);
            const r = parseInt(hex.substring(0, 2), 16);
            const g = parseInt(hex.substring(2, 4), 16);
            const b = parseInt(hex.substring(4, 6), 16);
            return `rgba(${r}, ${g}, ${b}, ${alpha})`;
        }
        return hexOrRgb;
    }

    animate(timestamp) {
        this.update(timestamp);
        this.render();
        requestAnimationFrame(this.animate);
    }
}
