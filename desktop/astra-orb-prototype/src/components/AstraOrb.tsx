import { memo, useCallback, useEffect, useRef, useState } from "react";
import Spline from "@splinetool/react-spline";
import type { Application } from "@splinetool/runtime";
import type { AstraState } from "../lib/states";
import { applyStateToOrb, type ActionResult } from "../lib/orbController";

type Props = {
  state: AstraState;
  sceneUrl: string;
  onReady?: (app: Application) => void;
  onResult?: (state: AstraState, results: ActionResult[]) => void;
  onError?: (message: string) => void;
};

/**
 * Canvas host for the real Spline scene. React never re-renders the Spline
 * component on state changes: the mapping is applied imperatively in an effect,
 * so changing state does not reload or remount the scene.
 */
function AstraOrbImpl({ state, sceneUrl, onReady, onResult, onError }: Props) {
  const appRef = useRef<Application | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);

  const handleLoad = useCallback(
    (app: Application) => {
      appRef.current = app;
      try {
        app.setBackgroundColor("transparent");
      } catch {
        // ignore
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
            Loading Spline scene…
          </div>
        )}
        {failed && (
          <div className="orb__error">
            <strong>Scene unavailable</strong>
            <span>{failed}</span>
            <span>Check the scene URL or network access.</span>
          </div>
        )}
      </div>
      <div className="orb__sheen" aria-hidden />
      <div className="orb__badge">{state}</div>
    </div>
  );
}

export const AstraOrb = memo(AstraOrbImpl);
