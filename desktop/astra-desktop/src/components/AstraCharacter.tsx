import { useEffect, useRef } from "react";
import { AstraRenderer } from "../character/renderer";
import type { AstraState } from "../lib/types";

interface Props {
  state: AstraState;
  level?: number;
  speechTick?: number;
  reduceMotion?: boolean;
  className?: string;
}

/**
 * Single-canvas character surface. All animation lives in the renderer so the
 * DOM stays at one element and hidden/visible windows both stay cheap.
 */
export function AstraCharacter({
  state,
  level,
  speechTick = 0,
  reduceMotion = false,
  className,
}: Props) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const rendererRef = useRef<AstraRenderer | null>(null);
  const live = useRef({ state, level, reduceMotion, speechTick });

  if (!rendererRef.current) {
    rendererRef.current = new AstraRenderer();
  }

  live.current = { state, level, reduceMotion, speechTick };

  useEffect(() => {
    rendererRef.current?.setState(state);
  }, [state]);

  useEffect(() => {
    if (rendererRef.current) {
      rendererRef.current.reduceMotion = reduceMotion;
    }
  }, [reduceMotion]);

  useEffect(() => {
    if (speechTick > 0) {
      rendererRef.current?.pulseMouth();
    }
  }, [speechTick]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const renderer = rendererRef.current;
    if (!canvas || !renderer) return;

    const context = canvas.getContext("2d");
    if (!context) return;

    let frame = 0;
    let last = performance.now();
    let cssWidth = 168;
    let cssHeight = 190;
    let dpr = Math.min(window.devicePixelRatio || 1, 2.5);

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      cssWidth = Math.max(1, rect.width);
      cssHeight = Math.max(1, rect.height);
      dpr = Math.min(window.devicePixelRatio || 1, 2.5);
      canvas.width = Math.round(cssWidth * dpr);
      canvas.height = Math.round(cssHeight * dpr);
    };

    resize();
    const observer = new ResizeObserver(resize);
    if (canvas.parentElement) observer.observe(canvas.parentElement);

    const loop = (now: number) => {
      const dt = (now - last) / 1000;
      last = now;

      const current = live.current;
      renderer.setState(current.state);
      renderer.reduceMotion = current.reduceMotion;

      if (typeof current.level === "number") {
        renderer.level = current.level;
      } else if (current.state === "LISTENING") {
        renderer.level =
          0.42 +
          0.26 * Math.sin(now / 210) +
          0.14 * Math.sin(now / 91 + 1.4) +
          0.08 * Math.sin(now / 37);
      } else {
        renderer.level = 0;
      }

      renderer.update(dt);
      renderer.render(context, cssWidth, cssHeight, dpr);
      frame = requestAnimationFrame(loop);
    };

    frame = requestAnimationFrame(loop);

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, []);

  return <canvas ref={canvasRef} className={className ?? "h-full w-full"} />;
}
