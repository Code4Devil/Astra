import { memo, useCallback, useEffect, useRef, useState } from "react";
import Spline from "@splinetool/react-spline";
import type { Application } from "@splinetool/runtime";
import type { AstraState } from "../lib/types";
import { applyStateToOrb, type ActionResult } from "../lib/orbController";
import "./AstraOrb.css";

export const SCENE_URL =
  "https://prod.spline.design/LPbbVL2IpW-RrEKx/scene.splinecode";

type Props = {
  state: AstraState;
  sceneUrl?: string;
  onReady?: (app: Application) => void;
  onResult?: (state: AstraState, results: ActionResult[]) => void;
  onError?: (message: string) => void;
};

function AstraOrbImpl({
  state,
  sceneUrl = SCENE_URL,
  onReady,
  onResult,
  onError,
}: Props) {
  const appRef = useRef<Application | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);

  const handleLoad = useCallback(
    (app: Application) => {
      appRef.current = app;
      // Attempt to make the scene background transparent so only the orb shows
      try {
        app.setBackgroundColor("transparent");
      } catch {
        // ignore - not all runtime versions support this
      }
      setLoaded(true);
      setFailed(null);
      onReady?.(app);
    },
    [onReady],
  );

  useEffect(() => {
    const app = appRef.current;
    if (!app || !loaded) return;
    const results = applyStateToOrb(app, state);
    onResult?.(state, results);
  }, [state, loaded, onResult]);

  useEffect(() => {
    const onWindowError = (event: ErrorEvent) => {
      if (event.message?.includes("spline") || event.message?.includes("fetch")) {
        setFailed(event.message);
        onError?.(event.message);
      }
    };
    window.addEventListener("error", onWindowError);
    return () => window.removeEventListener("error", onWindowError);
  }, [onError]);

  return (
    <div className={`orb orb--${state.toLowerCase()}`} data-state={state}>
      <div className="orb__halo" aria-hidden />
      <div className="orb__rings" aria-hidden>
        <span />
        <span />
      </div>
      <div className="orb__scene">
        <Spline scene={sceneUrl} onLoad={handleLoad} />
        {!loaded && !failed && (
          <div className="orb__loading">
            <span className="orb__spinner" />
            Loading orb…
          </div>
        )}
        {failed && (
          <div className="orb__error">
            <strong>Orb unavailable</strong>
            <span>{failed}</span>
          </div>
        )}
      </div>
      <div className="orb__sheen" aria-hidden />
      {/* Watermark cover: hides the "Made with Spline" badge baked into the scene bottom-right */}
      <div className="orb__watermark-cover" aria-hidden />
    </div>
  );
}

export const AstraOrb = memo(AstraOrbImpl);