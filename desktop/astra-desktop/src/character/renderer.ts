import type { AstraState } from "../lib/types";

/**
 * Astra Prism — the original Astra 3.0 character rendered on a single canvas.
 *
 * Design language:
 *  - a faceted kite/shield "core shell" with a luminous visor
 *  - a tilted orbital halo and a small astral spire
 *  - two swept energy fins that read as a silhouette at 64 px
 *  - cyan eyes, a lower core gem, and a drawn mouth
 *
 * Everything is procedural vector drawing on one <canvas>: no DOM armies, no
 * animation runtime beyond requestAnimationFrame.
 */

const BASE_W = 168;
const BASE_H = 190;

interface Accent {
  bright: string;
  deep: string;
  soft: string;
}

const ACCENTS: Record<AstraState, Accent> = {
  IDLE: { bright: "#7ff3ff", deep: "#22d3ee", soft: "rgba(103,232,249,0.35)" },
  LISTENING: { bright: "#9fe7ff", deep: "#38bdf8", soft: "rgba(125,211,252,0.5)" },
  THINKING: { bright: "#c4b5fd", deep: "#8b5cf6", soft: "rgba(167,139,250,0.4)" },
  SPEAKING: { bright: "#8ff7ff", deep: "#06b6d4", soft: "rgba(103,232,249,0.46)" },
  SUCCESS: { bright: "#a7f3d0", deep: "#10b981", soft: "rgba(110,231,183,0.4)" },
  ERROR: { bright: "#fecdd3", deep: "#f43f5e", soft: "rgba(251,113,133,0.42)" },
  SLEEPING: { bright: "#9fb3c8", deep: "#475569", soft: "rgba(100,116,139,0.26)" },
};

interface Particle {
  x: number;
  y: number;
  vx: number;
  vy: number;
  life: number;
  max: number;
  size: number;
  color: string;
}

function roundRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
) {
  const r = Math.min(radius, width / 2, height / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + width - r, y);
  ctx.quadraticCurveTo(x + width, y, x + width, y + r);
  ctx.lineTo(x + width, y + height - r);
  ctx.quadraticCurveTo(x + width, y + height, x + width - r, y + height);
  ctx.lineTo(x + r, y + height);
  ctx.quadraticCurveTo(x, y + height, x, y + height - r);
  ctx.lineTo(x, y + r);
  ctx.quadraticCurveTo(x, y, x + r, y);
  ctx.closePath();
}

export class AstraRenderer {
  state: AstraState = "IDLE";
  level = 0;
  reduceMotion = false;

  private t = 0;
  private enteredAt = 0;
  private blinkTimer = 2.4;
  private blinkPhase = -1;
  private blinkStrength = 1;
  private gaze = { x: 0, y: 0 };
  private gazeTarget = { x: 0, y: 0 };
  private gazeTimer = 1.8;
  private jaw = 0;
  private jawImpulse = 0;
  private smoothLevel = 0;
  private particles: Particle[] = [];
  private lastFrame = 0;

  setState(next: AstraState) {
    if (next === this.state) return;
    this.state = next;
    this.enteredAt = this.t;
    if (next === "SUCCESS") {
      this.burst("#6ee7b7", 16);
    } else if (next === "ERROR") {
      this.burst("#fb7185", 7);
    }
    if (next === "LISTENING") this.blinkTimer = 1.2;
  }

  pulseMouth() {
    this.jawImpulse = 1;
  }

  private burst(color: string, count: number) {
    if (this.reduceMotion) return;
    for (let i = 0; i < count; i += 1) {
      const angle = (Math.PI * 2 * i) / count + Math.random() * 0.4;
      const speed = 22 + Math.random() * 38;
      this.particles.push({
        x: 84,
        y: 96,
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed - 10,
        life: 0,
        max: 0.8 + Math.random() * 0.6,
        size: 1 + Math.random() * 1.8,
        color,
      });
    }
  }

  update(dtRaw: number) {
    const dt = Math.min(0.05, Math.max(0.001, dtRaw));
    this.t += dt;

    const state = this.state;
    const calm = state === "SLEEPING";
    const speed = this.reduceMotion ? 0.25 : 1;

    // --- blinking -----------------------------------------------------------
    const canBlink =
      state === "IDLE" || state === "LISTENING" || state === "THINKING" || state === "SPEAKING";
    if (canBlink) {
      this.blinkTimer -= dt;
      if (this.blinkTimer <= 0 && this.blinkPhase < 0) {
        this.blinkPhase = 0;
        this.blinkStrength = state === "LISTENING" ? 0.9 : 0.82;
        this.blinkTimer = (calm ? 6 : 2.4) + Math.random() * 4;
      }
    }
    if (this.blinkPhase >= 0) {
      this.blinkPhase += dt / 0.17;
      if (this.blinkPhase >= 1) this.blinkPhase = -1;
    }

    // --- gaze ---------------------------------------------------------------
    this.gazeTimer -= dt;
    if (this.gazeTimer <= 0) {
      switch (state) {
        case "IDLE":
          this.gazeTarget = {
            x: (Math.random() - 0.5) * 1.1,
            y: (Math.random() - 0.5) * 0.7,
          };
          break;
        case "LISTENING":
          this.gazeTarget = {
            x: Math.sin(this.t * 0.9) * 0.25,
            y: -0.15 + Math.sin(this.t * 1.3) * 0.12,
          };
          break;
        case "THINKING":
          this.gazeTarget = { x: 0.62, y: -0.55 };
          break;
        case "SLEEPING":
          this.gazeTarget = { x: 0, y: 0.4 };
          break;
        default:
          this.gazeTarget = { x: (Math.random() - 0.5) * 0.5, y: 0 };
          break;
      }
      this.gazeTimer = (state === "THINKING" ? 0.9 : 1.7) + Math.random() * 2.4;
    }
    const follow = Math.min(1, dt * 3.6 * speed);
    this.gaze.x += (this.gazeTarget.x - this.gaze.x) * follow;
    this.gaze.y += (this.gazeTarget.y - this.gaze.y) * follow;

    // --- speech -------------------------------------------------------------
    if (state === "SPEAKING") {
      const base =
        0.3 +
        0.28 * Math.sin(this.t * 11.4) +
        0.16 * Math.sin(this.t * 18.3 + 1.1) +
        0.12 * Math.sin(this.t * 7.1 + 0.4);
      const target = Math.max(0.06, Math.min(1, base + this.jawImpulse * 0.4));
      this.jaw += (target - this.jaw) * Math.min(1, dt * 22);
    } else {
      this.jaw += (0 - this.jaw) * Math.min(1, dt * 12);
    }
    this.jawImpulse = Math.max(0, this.jawImpulse - dt * 2.8);

    this.smoothLevel +=
      (Math.max(0, Math.min(1, this.level)) - this.smoothLevel) *
      Math.min(1, dt * 8);

    // --- particles ----------------------------------------------------------
    for (const particle of this.particles) {
      particle.life += dt;
      particle.x += particle.vx * dt * speed;
      particle.y += particle.vy * dt * speed;
      particle.vy += 26 * dt * speed;
      particle.vx *= 0.99;
    }
    this.particles = this.particles
      .filter((particle) => particle.life < particle.max)
      .slice(-48);

    this.lastFrame = dt;
  }

  render(ctx: CanvasRenderingContext2D, width: number, height: number, dpr: number) {
    const scale = Math.min(width / BASE_W, height / BASE_H);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.save();
    ctx.translate((width - BASE_W * scale) / 2, (height - BASE_H * scale) / 2);
    ctx.scale(scale, scale);

    this.drawScene(ctx);

    ctx.restore();
  }

  private drawScene(ctx: CanvasRenderingContext2D) {
    const state = this.state;
    const accent = ACCENTS[state];
    const calm = state === "SLEEPING";
    const canFloat = !this.reduceMotion;
    const bob =
      (calm ? Math.sin(this.t * 0.7) * 0.6 : Math.sin(this.t * 1.35) * 1.25) *
      (canFloat ? 1 : 0.2);
    const breathe = canFloat ? 1 + Math.sin(this.t * 1.35) * 0.008 : 1;
    const thinking = state === "THINKING";
    const listening = state === "LISTENING";
    const success = state === "SUCCESS";
    const error = state === "ERROR";
    const speaking = state === "SPEAKING";

    const cx = 84;
    const cy = 88 + bob;
    const R = 46 * breathe;

    // Ambient aura ---------------------------------------------------------
    const aura = ctx.createRadialGradient(cx, cy + 4, 8, cx, cy + 4, 82);
    aura.addColorStop(0, accent.soft);
    aura.addColorStop(0.55, "rgba(34,211,238,0.05)");
    aura.addColorStop(1, "rgba(0,0,0,0)");
    ctx.save();
    ctx.globalAlpha = calm ? 0.4 : listening ? 1 : 0.8;
    ctx.fillStyle = aura;
    ctx.beginPath();
    ctx.arc(cx, cy + 4, 82, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // Grounding glow -------------------------------------------------------
    const ground = ctx.createRadialGradient(cx, 162, 2, cx, 162, 30);
    ground.addColorStop(0, accent.soft);
    ground.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = ground;
    ctx.beginPath();
    ctx.ellipse(cx, 162, 30, 6, 0, 0, Math.PI * 2);
    ctx.fill();

    // Orbital halo (back half) --------------------------------------------
    const haloAngle = -0.34 + Math.sin(this.t * 0.35) * 0.05;
    const haloSpin = thinking ? this.t * 1.9 : this.t * 0.42;
    ctx.save();
    ctx.translate(cx, cy + 2);
    ctx.rotate(haloAngle);
    const haloR = R * 1.32;
    const haloY = R * 0.46;
    ctx.lineWidth = 1.5;
    const haloGrad = ctx.createLinearGradient(-haloR, 0, haloR, 0);
    haloGrad.addColorStop(0, "rgba(34,211,238,0)");
    haloGrad.addColorStop(0.25, accent.deep);
    haloGrad.addColorStop(0.55, accent.bright);
    haloGrad.addColorStop(0.85, accent.deep);
    haloGrad.addColorStop(1, "rgba(34,211,238,0)");
    ctx.strokeStyle = haloGrad;
    ctx.globalAlpha = calm ? 0.32 : 0.62;
    ctx.shadowColor = accent.deep;
    ctx.shadowBlur = 8;
    ctx.beginPath();
    ctx.ellipse(0, 0, haloR, haloY, 0, 0, Math.PI * 2);
    ctx.stroke();

    // A small satellite node travelling the halo.
    const nodeAngle = haloSpin;
    const nodeX = Math.cos(nodeAngle) * haloR;
    const nodeY = Math.sin(nodeAngle) * haloY;
    ctx.shadowBlur = 10;
    ctx.fillStyle = accent.bright;
    ctx.globalAlpha = calm ? 0.4 : 0.95;
    ctx.beginPath();
    ctx.arc(nodeX, nodeY, 1.9, 0, Math.PI * 2);
    ctx.fill();

    if (thinking) {
      ctx.setLineDash([3, 9]);
      ctx.globalAlpha = 0.4;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.ellipse(0, 0, haloR * 0.86, haloY * 0.86, 0, this.t * 1.2, this.t * 1.2 + Math.PI * 1.6);
      ctx.stroke();
      ctx.setLineDash([]);
    }
    ctx.restore();

    // Listening waveform ring ---------------------------------------------
    if (listening) {
      const bars = 30;
      const ringR = R * 1.18;
      for (let i = 0; i < bars; i += 1) {
        const angle = (Math.PI * 2 * i) / bars - Math.PI / 2;
        const wave =
          Math.sin(this.t * 6.5 + i * 0.75) * 0.5 +
          Math.sin(this.t * 3.1 + i * 0.32) * 0.5;
        const amplitude = 0.25 + this.smoothLevel * 0.9;
        const length = 2 + Math.max(0, wave + 1) * 4.2 * amplitude;
        const x1 = cx + Math.cos(angle) * ringR;
        const y1 = cy + 4 + Math.sin(angle) * ringR;
        const x2 = cx + Math.cos(angle) * (ringR + length);
        const y2 = cy + 4 + Math.sin(angle) * (ringR + length);
        ctx.strokeStyle = accent.bright;
        ctx.globalAlpha = 0.28 + Math.max(0, wave) * 0.45;
        ctx.lineWidth = 1.4;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
    }

    // Energy fins ----------------------------------------------------------
    const finSway = Math.sin(this.t * (thinking ? 2.6 : 1.1)) * (this.reduceMotion ? 0.4 : 1.6);
    for (const side of [-1, 1] as const) {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.scale(side, 1);
      const finGrad = ctx.createLinearGradient(R * 0.6, -R * 0.5, R * 1.0, R * 0.7);
      finGrad.addColorStop(0, "rgba(56,189,248,0.42)");
      finGrad.addColorStop(0.5, `${accent.deep}66`);
      finGrad.addColorStop(1, "rgba(56,189,248,0)");
      ctx.fillStyle = finGrad;
      ctx.beginPath();
      ctx.moveTo(R * 0.62, -R * 0.52);
      ctx.quadraticCurveTo(R * 1.12 + finSway, -R * 0.1, R * 0.74 + finSway * 0.6, R * 0.72);
      ctx.quadraticCurveTo(R * 0.78, R * 0.18, R * 0.56, -R * 0.1);
      ctx.closePath();
      ctx.fill();

      ctx.strokeStyle = accent.bright;
      ctx.globalAlpha = 0.35;
      ctx.lineWidth = 0.9;
      ctx.beginPath();
      ctx.moveTo(R * 0.66, -R * 0.42);
      ctx.quadraticCurveTo(R * 0.98 + finSway, R * 0.02, R * 0.76 + finSway * 0.5, R * 0.6);
      ctx.stroke();
      ctx.restore();
    }

    // Astral spire ---------------------------------------------------------
    ctx.save();
    ctx.translate(cx, cy);
    const spireGrad = ctx.createLinearGradient(0, -R * 1.6, 0, -R * 1.05);
    spireGrad.addColorStop(0, `${accent.bright}00`);
    spireGrad.addColorStop(0.35, accent.bright);
    spireGrad.addColorStop(1, accent.deep);
    ctx.strokeStyle = spireGrad;
    ctx.lineWidth = 1.4;
    ctx.lineCap = "round";
    ctx.shadowColor = accent.deep;
    ctx.shadowBlur = 6;
    ctx.beginPath();
    ctx.moveTo(0, -R * 1.16);
    ctx.lineTo(0, -R * 1.42);
    ctx.stroke();
    ctx.fillStyle = accent.bright;
    ctx.beginPath();
    ctx.moveTo(0, -R * 1.52);
    ctx.lineTo(2.2, -R * 1.43);
    ctx.lineTo(0, -R * 1.36);
    ctx.lineTo(-2.2, -R * 1.43);
    ctx.closePath();
    ctx.fill();
    ctx.restore();

    // Shell ----------------------------------------------------------------
    ctx.save();
    ctx.translate(cx, cy);
    const bodyGrad = ctx.createLinearGradient(0, -R * 1.16, 0, R * 1.12);
    bodyGrad.addColorStop(0, "#213a55");
    bodyGrad.addColorStop(0.32, "#132335");
    bodyGrad.addColorStop(0.72, "#0a1420");
    bodyGrad.addColorStop(1, "#050b12");
    ctx.beginPath();
    ctx.moveTo(0, -R * 1.16);
    ctx.bezierCurveTo(R * 0.34, -R * 1.16, R * 0.62, -R * 0.95, R * 0.7, -R * 0.52);
    ctx.bezierCurveTo(R * 0.82, R * 0.05, R * 0.52, R * 0.74, 0, R * 1.12);
    ctx.bezierCurveTo(-R * 0.52, R * 0.74, -R * 0.82, R * 0.05, -R * 0.7, -R * 0.52);
    ctx.bezierCurveTo(-R * 0.62, -R * 0.95, -R * 0.34, -R * 1.16, 0, -R * 1.16);
    ctx.closePath();
    ctx.fillStyle = bodyGrad;
    ctx.fill();

    // Rim light
    ctx.lineWidth = 1.35;
    const rim = ctx.createLinearGradient(0, -R * 1.2, 0, R * 1.1);
    rim.addColorStop(0, calm ? "rgba(148,163,184,0.35)" : `${accent.bright}dd`);
    rim.addColorStop(0.45, calm ? "rgba(100,116,139,0.18)" : `${accent.deep}55`);
    rim.addColorStop(1, "rgba(56,189,248,0.08)");
    ctx.strokeStyle = rim;
    ctx.shadowColor = accent.deep;
    ctx.shadowBlur = calm ? 0 : 9;
    ctx.stroke();

    // Faceted highlights
    ctx.shadowBlur = 0;
    ctx.globalAlpha = 0.18;
    ctx.strokeStyle = accent.bright;
    ctx.lineWidth = 0.8;
    ctx.beginPath();
    ctx.moveTo(-R * 0.7, -R * 0.5);
    ctx.lineTo(-R * 0.42, R * 0.1);
    ctx.lineTo(0, R * 1.12);
    ctx.stroke();
    ctx.globalAlpha = 1;

    // Visor ----------------------------------------------------------------
    const visorW = R * 1.2;
    const visorH = R * 0.72;
    const visorY = -R * 0.62;
    roundRect(ctx, -visorW / 2, visorY, visorW, visorH, R * 0.28);
    const visorGrad = ctx.createLinearGradient(0, visorY, 0, visorY + visorH);
    visorGrad.addColorStop(0, "#040a11");
    visorGrad.addColorStop(0.55, "#07131d");
    visorGrad.addColorStop(1, "#0b1c27");
    ctx.fillStyle = visorGrad;
    ctx.fill();
    ctx.strokeStyle = calm ? "rgba(100,116,139,0.35)" : "rgba(103,232,249,0.28)";
    ctx.lineWidth = 1;
    ctx.stroke();

    // Visor inner glow
    const visorGlow = ctx.createLinearGradient(0, visorY, 0, visorY + visorH * 0.5);
    visorGlow.addColorStop(0, `${accent.deep}44`);
    visorGlow.addColorStop(1, "rgba(0,0,0,0)");
    roundRect(ctx, -visorW / 2 + 1, visorY + 1, visorW - 2, visorH - 2, R * 0.27);
    ctx.fillStyle = visorGlow;
    ctx.fill();

    // Eyes -----------------------------------------------------------------
    const eyeOpenBase =
      state === "SLEEPING"
        ? 0.05
        : state === "ERROR"
          ? 0.62
          : state === "THINKING"
            ? 0.78
            : state === "LISTENING"
              ? 1.06
              : state === "SPEAKING"
                ? 0.96
                : 1;
    const blink =
      this.blinkPhase >= 0
        ? Math.sin(Math.min(1, this.blinkPhase) * Math.PI) * this.blinkStrength
        : 0;
    const eyeOpen = success ? 0 : Math.max(0.04, eyeOpenBase * (1 - blink * 0.95));
    const eyeY = visorY + visorH * 0.52;
    const eyeGap = R * 0.24;
    const eyeW = R * 0.25;
    const eyeH = R * 0.33;
    const gazeX = this.gaze.x * R * 0.07;
    const gazeY = this.gaze.y * R * 0.06;

    const browTilt = error ? -0.34 : thinking ? -0.1 : 0;

    for (const side of [-1, 1] as const) {
      const ex = side * eyeGap;
      const ey = eyeY + gazeY;

      if (success) {
        // Happy, upward-curved eyes.
        ctx.strokeStyle = accent.bright;
        ctx.lineWidth = 2.1;
        ctx.lineCap = "round";
        ctx.shadowColor = accent.deep;
        ctx.shadowBlur = 7;
        ctx.beginPath();
        ctx.moveTo(ex - eyeW * 0.48, ey + 2);
        ctx.quadraticCurveTo(ex, ey - eyeH * 0.5, ex + eyeW * 0.48, ey + 2);
        ctx.stroke();
        ctx.shadowBlur = 0;
        continue;
      }

      const h = Math.max(1.2, eyeH * eyeOpen);
      // Sclera / lens
      roundRect(ctx, ex - eyeW / 2 + gazeX, ey - h / 2, eyeW, h, Math.min(eyeW, h) / 2);
      const lens = ctx.createLinearGradient(0, ey - h / 2, 0, ey + h / 2);
      lens.addColorStop(0, "#ffffff");
      lens.addColorStop(0.35, accent.bright);
      lens.addColorStop(1, accent.deep);
      ctx.fillStyle = lens;
      ctx.shadowColor = accent.deep;
      ctx.shadowBlur = calm ? 2 : 8;
      ctx.fill();
      ctx.shadowBlur = 0;

      if (h > 3) {
        // Pupil / aperture
        ctx.fillStyle = calm ? "rgba(15,23,42,0.7)" : "rgba(2,18,26,0.72)";
        ctx.beginPath();
        ctx.ellipse(
          ex + gazeX * 1.35,
          ey + gazeY * 0.7,
          eyeW * 0.27,
          Math.max(0.6, h * 0.31),
          0,
          0,
          Math.PI * 2,
        );
        ctx.fill();

        // Glint
        ctx.fillStyle = "rgba(255,255,255,0.92)";
        ctx.beginPath();
        ctx.arc(
          ex - eyeW * 0.17 + gazeX,
          ey - h * 0.2,
          Math.max(0.7, eyeW * 0.09),
          0,
          Math.PI * 2,
        );
        ctx.fill();
      }

      // Eyelid / brow accent
      if (browTilt !== 0) {
        ctx.strokeStyle = accent.bright;
        ctx.globalAlpha = 0.75;
        ctx.lineWidth = 1.6;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(ex - eyeW * 0.55, ey - h * 0.72 - side * 1.5);
        ctx.lineTo(ex + eyeW * 0.55, ey - h * 0.72 + side * 1.5 + browTilt * 4);
        ctx.stroke();
        ctx.globalAlpha = 1;
      }
    }

    // Mouth ----------------------------------------------------------------
    const mouthY = visorY + visorH + R * 0.18;
    if (speaking) {
      const open = Math.max(0.08, this.jaw);
      const mouthW = R * 0.2 + R * 0.1 * open;
      const mouthH = 1.2 + open * R * 0.22;
      ctx.save();
      ctx.shadowColor = accent.deep;
      ctx.shadowBlur = 8;
      const mouthGrad = ctx.createLinearGradient(0, mouthY - mouthH, 0, mouthY + mouthH);
      mouthGrad.addColorStop(0, accent.bright);
      mouthGrad.addColorStop(1, accent.deep);
      ctx.fillStyle = mouthGrad;
      roundRect(ctx, -mouthW, mouthY - mouthH / 2, mouthW * 2, mouthH, mouthH / 2);
      ctx.fill();
      ctx.restore();
    } else {
      const curve =
        success ? -3.2 : error ? 2.4 : state === "SLEEPING" ? 0 : -1.6;
      const half = success ? R * 0.18 : R * 0.16;
      ctx.strokeStyle = calm ? "rgba(148,163,184,0.45)" : accent.bright;
      ctx.globalAlpha = calm ? 0.55 : 0.85;
      ctx.lineWidth = 1.5;
      ctx.lineCap = "round";
      ctx.shadowColor = accent.deep;
      ctx.shadowBlur = 5;
      ctx.beginPath();
      ctx.moveTo(-half, mouthY);
      ctx.quadraticCurveTo(0, mouthY + curve, half, mouthY);
      ctx.stroke();
      ctx.shadowBlur = 0;
      ctx.globalAlpha = 1;
    }

    // Core gem -------------------------------------------------------------
    const coreY = R * 0.62;
    const pulse = calm ? 0.6 : 0.75 + Math.sin(this.t * (speaking ? 8 : 2.2)) * 0.18;
    ctx.save();
    ctx.translate(0, coreY);
    ctx.scale(pulse, pulse);
    const coreGrad = ctx.createRadialGradient(0, 0, 0, 0, 0, R * 0.16);
    coreGrad.addColorStop(0, "#ffffff");
    coreGrad.addColorStop(0.4, accent.bright);
    coreGrad.addColorStop(1, `${accent.deep}00`);
    ctx.fillStyle = coreGrad;
    ctx.shadowColor = accent.deep;
    ctx.shadowBlur = calm ? 3 : 10;
    ctx.beginPath();
    ctx.moveTo(0, -R * 0.13);
    ctx.lineTo(R * 0.085, 0);
    ctx.lineTo(0, R * 0.13);
    ctx.lineTo(-R * 0.085, 0);
    ctx.closePath();
    ctx.fill();
    ctx.restore();

    // Halo front accent (sells the orbit) ----------------------------------
    ctx.save();
    ctx.translate(0, 2);
    ctx.rotate(haloAngle);
    ctx.globalAlpha = calm ? 0.18 : 0.42;
    ctx.strokeStyle = accent.bright;
    ctx.lineWidth = 1.1;
    ctx.beginPath();
    ctx.ellipse(0, 0, haloR, haloY, 0, Math.PI * 0.06, Math.PI * 0.94);
    ctx.stroke();
    ctx.restore();

    // Thinking motes -------------------------------------------------------
    if (thinking) {
      for (let i = 0; i < 3; i += 1) {
        const angle = this.t * (1.3 + i * 0.4) + (i * Math.PI * 2) / 3;
        const orbit = R * (0.62 + i * 0.17);
        const px = Math.cos(angle) * orbit;
        const py = Math.sin(angle) * orbit * 0.9 - R * 0.05;
        ctx.fillStyle = accent.bright;
        ctx.globalAlpha = 0.35 + 0.25 * Math.sin(this.t * 2 + i);
        ctx.beginPath();
        ctx.arc(px, py, 1.5, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
    }

    ctx.restore(); // body translate

    // Sleeping glyphs ------------------------------------------------------
    if (calm) {
      ctx.save();
      ctx.fillStyle = "rgba(148,163,184,0.5)";
      ctx.font = "600 9px ui-sans-serif, system-ui, sans-serif";
      for (let i = 0; i < 3; i += 1) {
        const phase = (this.t * 0.35 + i * 0.33) % 1;
        const alpha = Math.sin(phase * Math.PI) * 0.55;
        ctx.globalAlpha = alpha;
        ctx.fillText("z", cx + 34 + i * 7, cy - 42 - phase * 22 + i * 3);
      }
      ctx.restore();
    }

    // Burst particles ------------------------------------------------------
    for (const particle of this.particles) {
      const alpha = 1 - particle.life / particle.max;
      ctx.globalAlpha = Math.max(0, alpha);
      ctx.fillStyle = particle.color;
      ctx.shadowColor = particle.color;
      ctx.shadowBlur = 6;
      ctx.beginPath();
      ctx.arc(particle.x, particle.y, particle.size, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
    ctx.shadowBlur = 0;
  }
}
