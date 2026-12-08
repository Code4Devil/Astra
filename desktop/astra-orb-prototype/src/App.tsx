import { useCallback, useRef, useState } from "react";
import type { Application } from "@splinetool/runtime";
import { AstraOrb } from "./components/AstraOrb";
import { inspectScene, type SceneReport } from "./lib/inspect";
import {
  describeMapping,
  ORB_MAPPING,
  setOrbRendering,
  type ActionResult,
} from "./lib/orbController";
import { ASTRA_STATES, STATE_META, type AstraState } from "./lib/states";

const SCENE_URL =
  "https://prod.spline.design/LPbbVL2IpW-RrEKx/scene.splinecode";

type Props = {
  sceneUrl?: string;
};

export default function App({ sceneUrl = SCENE_URL }: Props) {
  const [state, setState] = useState<AstraState>("IDLE");
  const [report, setReport] = useState<SceneReport | null>(null);
  const [results, setResults] = useState<ActionResult[]>([]);
  const [paused, setPaused] = useState(false);
  const [clickThrough, setClickThrough] = useState(false);
  const [transparentStage, setTransparentStage] = useState(false);
  const [showInspector, setShowInspector] = useState(false);
  const appRef = useRef<Application | null>(null);

  const handleReady = useCallback(
    (app: Application) => {
      appRef.current = app;
      (window as unknown as Record<string, unknown>).__ASTRA_APP__ = app;
      try {
        setReport(inspectScene(app, sceneUrl));
      } catch (error) {
        console.warn("Scene inspection failed", error);
      }
    },
    [sceneUrl],
  );

  const handleResult = useCallback(
    (_state: AstraState, next: ActionResult[]) => {
      setResults(next);
    },
    [],
  );

  const togglePause = () => {
    const next = !paused;
    setPaused(next);
    setOrbRendering(appRef.current, !next);
  };

  return (
    <main className="app">
      <header className="app__header">
        <div>
          <p className="eyebrow">Astra 3.0 · isolated prototype</p>
          <h1>Spline orb test bench</h1>
          <p className="muted">
            Real scene: <code>{SCENE_URL.replace("https://", "")}</code>
          </p>
        </div>
        <button
          className="ghost"
          onClick={() => setShowInspector((open) => !open)}
          aria-expanded={showInspector}
        >
          {showInspector ? "Hide inspection" : "Inspect scene"}
        </button>
      </header>

      <section className="stage-wrap">
        <div
          className={`stage ${transparentStage ? "stage--transparent" : ""}`}
          data-click-through={clickThrough || undefined}
        >
          <AstraOrb
            state={state}
            sceneUrl={sceneUrl}
            onReady={handleReady}
            onResult={handleResult}
          />
          <div className="stage__hint">
            {STATE_META[state].hint}
            {results.map((result) => (
              <span
                key={`${result.kind}-${result.target}`}
                className={`pill pill--${result.kind}`}
              >
                {result.kind}: {result.detail}
              </span>
            ))}
          </div>
        </div>

        <aside className="controls">
          <h2>States</h2>
          <div className="state-grid">
            {ASTRA_STATES.map((name) => (
              <button
                key={name}
                className={`state-btn ${name === state ? "is-active" : ""}`}
                style={
                  { "--accent": STATE_META[name].accent } as React.CSSProperties
                }
                onClick={() => setState(name)}
                aria-pressed={name === state}
              >
                <span className="state-btn__dot" />
                {STATE_META[name].label}
              </button>
            ))}
          </div>

          <h2>Runtime tests</h2>
          <label className="switch">
            <input type="checkbox" checked={paused} onChange={togglePause} />
            <span>Pause Spline rendering (app.stop)</span>
          </label>
          <label className="switch">
            <input
              type="checkbox"
              checked={clickThrough}
              onChange={(event) => setClickThrough(event.target.checked)}
            />
            <span>Pointer click-through (canvas ignores mouse)</span>
          </label>
          <label className="switch">
            <input
              type="checkbox"
              checked={transparentStage}
              onChange={(event) => setTransparentStage(event.target.checked)}
            />
            <span>Transparent stage background (window test)</span>
          </label>

          <h2>State mapping</h2>
          <ul className="list">
            {ASTRA_STATES.map((name) => (
              <li key={name}>
                <strong>{name}</strong>
                <span>{describeMapping(name)}</span>
              </li>
            ))}
          </ul>

          <p className="muted small">
            Desktop integration is intentionally absent here. Click-through is a
            CSS-only test of whether the orb may ignore pointer input when hosted
            in a draggable Tauri window.
          </p>
        </aside>
      </section>

      {showInspector && (
        <section className="inspector">
          <div className="inspector__head">
            <h2>Runtime inspection</h2>
            <span className="muted small">
              {report
                ? `${report.objectCount} objects · ${report.drivableStates.length} keyframe states · ${report.events.length} live events`
                : "Scene not loaded yet"}
            </span>
          </div>

          {report ? (
            <div className="inspector__grid">
              <div className="panel">
                <h3>Scene objects</h3>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Name</th>
                        <th>Type</th>
                        <th>States</th>
                        <th>Events</th>
                      </tr>
                    </thead>
                    <tbody>
                      {report.objects.map((object) => (
                        <tr key={object.id}>
                          <td style={{ paddingLeft: `${object.depth * 12 + 8}px` }}>
                            {object.name}
                          </td>
                          <td>{object.type}</td>
                          <td>
                            {object.states.length
                              ? object.states.map((entry) => entry.name).join(", ")
                              : "—"}
                          </td>
                          <td>{object.events.length ? object.events.join(", ") : "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <h3>Drivable keyframe states</h3>
                {report.drivableStates.length === 0 ? (
                  <p className="muted small">None authored.</p>
                ) : (
                  <ul className="list">
                    {report.drivableStates.map((entry) => (
                      <li key={`${entry.object}-${entry.id}`}>
                        <strong>{entry.object}</strong>
                        <span>
                          {entry.name} · {entry.id.slice(0, 8)}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="panel">
                <h3>Live events</h3>
                {report.events.length === 0 ? (
                  <p className="muted small">No Spline events authored.</p>
                ) : (
                  <ul className="list">
                    {report.events.map((entry) => (
                      <li key={entry.object}>
                        <strong>{entry.object}</strong>
                        <span>{entry.events.length} object(s)</span>
                      </li>
                    ))}
                  </ul>
                )}

                <h3>Variables</h3>
                {Object.keys(report.variables).length === 0 ? (
                  <p className="muted small">No scene variables.</p>
                ) : (
                  <ul className="list">
                    {Object.entries(report.variables).map(([name, value]) => (
                      <li key={name}>
                        <strong>{name}</strong>
                        <span>{String(value)}</span>
                      </li>
                    ))}
                  </ul>
                )}

                <h3>Scene facts</h3>
                <ul className="list">
                  <li>
                    <strong>Event types</strong>
                    <span>{report.eventTypes.join(", ") || "—"}</span>
                  </li>
                  <li>
                    <strong>Render mode</strong>
                    <span>{report.renderMode}</span>
                  </li>
                  <li>
                    <strong>Data version</strong>
                    <span>{report.dataVersion ?? "—"}</span>
                  </li>
                  <li>
                    <strong>getAllObjects()</strong>
                    <span>
                      {report.getAllObjectsError
                        ? `throws: ${report.getAllObjectsError}`
                        : "ok"}
                    </span>
                  </li>
                </ul>

                <p className="muted small">
                  {Object.keys(ORB_MAPPING).length} of {ASTRA_STATES.length}{" "}
                  logical states mapped. CSS effects are labelled as CSS in the
                  pill above the orb.
                </p>
              </div>
            </div>
          ) : (
            <p className="muted small">Waiting for the Spline runtime…</p>
          )}
        </section>
      )}

      <footer className="app__footer muted small">
        Isolated from Astra’s production UI and Python backend. Scene runs from
        the published Spline URL.
      </footer>
    </main>
  );
}
