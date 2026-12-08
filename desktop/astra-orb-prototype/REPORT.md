# Astra Orb — Spline Inspection & Prototype Report

Isolated React prototype. Nothing here touches Astra's production UI, Python backend,
Quickshell, or Tauri configuration. Scene: `https://prod.spline.design/LPbbVL2IpW-RrEKx/scene.splinecode`.

## 1. Scene inspection

### Runtime
- `@splinetool/react-spline` 4.2.0 / `@splinetool/runtime` 1.12.98
- WebGL 2.0, `renderMode: auto`
- GPU: `ANGLE (AMD, AMD Radeon Graphics (radeonsi renoir ACO), OpenGL ES 3.2)`
- `app.data` keys: `schema`, `scene`, `frames`, `shared`, `version`
- `app.getVariables()` returns `{}` — **no scene variables exist**
- `app.getSplineEvents()` returns `event name → {uuid: CustomEvent}` (keyed by event name, not object name)

### Object count: 22

| # | Name | Type | States | Events |
|---|------|------|--------|--------|
| 1 | Scene 1 | Page | — | — |
| 2 | eyes | Empty | — | — |
| 3 | 眼睛 Instance | (instance) | — | — |
| 4 | 眼睛 | Component | — | — |
| 5 | Rectangle | (mesh, the eye) | `State`, `State 2` | — |
| 6 | 青色 | mesh | `State` | — |
| 7 | 青色 2 | mesh | — | — |
| 8 | 青色 3 | mesh | — | — |
| 9 | 黄色 | mesh | — | — |
| 10 | 紫色 | mesh | `State` | — |
| 11 | 紫色 2 | mesh | — | — |
| 12 | 靛蓝 2 | mesh | — | — |
| 13 | 红色 | mesh | — | — |
| 14 | 红色 2 | mesh | — | — |
| 15 | 玻璃球 | Empty | — | MouseHover |
| 16 | Sphere | mesh | `State` | — |
| 17 | Camera 2 | Orthographic | — | — |
| 18 | Group 8 | Empty | — | — |
| 19 | Particle Emitter | emitter | — | — |
| 20 | Particle Emitter 2 | emitter | — | — |
| 21 | Ellipse | mesh | `State` | — |
| 22 | Ellipse 2 | mesh | `State` | — |

Names are the author's own (青色 cyan, 黄色 yellow, 紫色 purple, 靛蓝 indigo, 红色 red,
玻璃球 glass sphere, 眼睛 eyes).

### Authored keyframe states (only 4 objects carry states)
- `Rectangle` (eye mesh, id `6e332d38-cd21-4d7c-b87f-a3f8886ddc40`): `State` = closed (scale.y 0.1), `State 2` = open (scale.y 1.0)
- `青色`: `State` = rotation 360° loop
- `Sphere`: `State` = texture/material animation
- `Ellipse`, `Ellipse 2`: `State` = alpha 0

### Events
- `Start` autoplay transitions, repeat `-1` (6 of them) — drive the ambient loops
- `MouseHover` `Toggle` on `玻璃球`, targeting object `c225b50c-a9dc-42b9-b84d-cd09dc453f5e`, state `ad7550fc-9c4e-49f1-a01e-467d2968c399`

### Important API caveat
`app.getAllObjects()` **throws** on this scene: `_createProxyObject` reads `.map` of
undefined, re-thrown through `_createProxyObject`/`traverseEntity`. Inspection and
driving therefore use `app.data.scene.objects` (authoring tree) plus
`findObjectByName` / `findObjectById`. `frames` in `app.data` are viewport frames
(preset, allowResponsive, size, coords, sceneScale, color) and carry no animation names.

### Verified driving
`object.transition({ to: "State" | "State 2" })` on the eye mesh works: measured
scale.y went 1.0 → 0.1 → 1.0, and `object.state` reported the name.

## 2. State → animation mapping

| Astra state | Real Spline action | Extra | Kind reported |
|---|---|---|---|
| IDLE | `Rectangle` → `State 2` (eyes open) | ambient `Start` loops keep running | `state` |
| LISTENING | `Rectangle` → `State 2` (eyes open) | CSS listening halo | `state` + `css` |
| THINKING | `Rectangle` → `State 2` (eyes open) | CSS thinking rings | `state` + `css` |
| SPEAKING | `Rectangle` → `State 2` (eyes open) | CSS speaking pulse | `state` + `css` |
| SUCCESS | `Rectangle` → `State 2` (eyes open) | CSS success glow | `state` + `css` |
| ERROR | `Rectangle` → `State 2` (eyes open) | CSS error shake | `state` + `css` |
| SLEEPING | `Rectangle` → `State` (eyes closed, scale.y 0.1) | CSS dim | `state` + `css` |

There is no authored listening/thinking/speaking/success/error animation, so those
states combine the real eye state with clearly-labelled CSS effects. The pill above
the orb reports each action's real `kind` (`state`/`variable`/`property`/`css`),
so CSS-only effects are never presented as Spline animations. No scene variables
exist, so the `variable` path is unused but retained for future scenes.

## 3. React architecture (no reload on state change)
- React holds only the logical state (`useState<AstraState>`).
- `AstraOrb` is `memo`-ized; `onReady`/`onResult` are stable via `useCallback`.
- The Spline mapping runs imperatively inside a `useEffect` keyed on `[state, loaded]`,
  so changing state does **not** remount or reload the `<Spline>` component.
- Verified live: the same `<canvas>` element and the same `__ASTRA_APP__` instance
  persisted across state changes; only `object.state` / scale.y changed.

## 4. Runtime tests

| Test | Result |
|---|---|
| Scene load | OK — spinner → scene, no error overlay |
| No reload on state change | OK — same canvas + app instance |
| Smooth transitions | OK — 450 ms `transition()`; scale.y 1→0.1→1 |
| Responsive scaling (compact) | OK — at 380 px viewport: orb 259×259, ratio 1:1, canvas backing 259×259 (dpr 1) |
| Transparent stage | OK — checkerboard gradient applies; `.stage[data-click-through] .orb__scene { pointer-events: none }` |
| Click-through toggle | OK — computed `pointer-events` flips `none` ↔ `auto` |
| Pause rendering | OK — `app.stop()` sets `isStopped: true`; frame counter growth 1350/1.5 s → 0; page rAF stays 60 fps |
| Mouse vs desktop dragging | **Not testable in browser** — depends on Tauri window dragging; documented as unverified (see §6) |

## 5. Performance observations
- Spline renderer: `app._renderer.info.render.frame` grew **1350 frames in 1.5 s** while running, **0 while stopped**.
- Page rAF: ~60 fps in both running and stopped cases.
- JS heap: **58 MB** of a 4192 MB limit.
- No unnecessary React re-renders on state change: state is applied imperatively;
  `AstraOrb` is memoized and callbacks are stable.

## 6. Network / offline findings
- Scene fetch (cache-busted): **3268 ms**, **1,466,003 bytes**, `application/json`, HTTP 200.
- Cached load: **11 ms**.
- **Internet is required** for the current setup (scene loaded from the published Spline URL).
- Offline bundling is **not** implemented/tested: would require downloading the
  `.splinecode` plus the runtime assets and serving them locally; recommended only
  after the prototype is accepted. WebGL compatibility is the host browser's
  (Chromium on Linux/AMD tested here).

## 7. Tauri 2 recommendation (architecture only — not implemented)
- Transparent floating window: `transparent: true`, `decorations: false`, `always_on_top: true`.
- Draggable: use Tauri's drag region (`data-tauri-drag-region`) on a compact panel
  chrome; keep the orb canvas `pointer-events: none` while dragging (already
  toggle-tested via CSS) so drags are not swallowed by WebGL.
- Compact panel + settings window as separate webviews/routes.
- Hit-testing caveat: with `pointer-events: none` on the canvas, hover-driven Spline
  events (the `MouseHover` toggle on `玻璃球`) will not fire; decide per-state
  whether the orb should be interactive.
- Offline: bundle the `.splinecode` locally and point `scene` at a `tauri://`/asset
  URL; verify asset load time and WebGL on Windows/macOS before claiming support.
- **Not verified on Windows/Linux beyond this Linux/Chromium machine.** No claim of
  cross-platform compatibility is made.

## 8. Files
```
desktop/astra-orb-prototype/
├── package.json            # dev / build / preview scripts
├── vite.config.ts          # host 127.0.0.1, port 1430, strictPort
├── index.html
├── src/
│   ├── App.tsx             # test bench: state buttons, runtime toggles, inspector
│   ├── main.tsx
│   ├── styles.css
│   ├── components/AstraOrb.tsx   # memoized Spline host, imperative effect
│   └── lib/
│       ├── states.ts       # 7 Astra states + accents
│       ├── orbController.ts # mapping, applyStateToOrb, setOrbRendering
│       └── inspect.ts      # authoring-tree inspector
└── REPORT.md               # this file
```

## 9. Run commands
```bash
cd desktop/astra-orb-prototype
bun install
bun run dev      # http://127.0.0.1:1430
bun run build    # tsc --noEmit && vite build  (currently clean)
```

## 10. Verification performed / not performed
Performed: `bun run build` (clean, chunk-size warnings only); dev server HTTP 200;
live scene inspection; eye state transitions (scale.y 1↔0.1); no-reload check
(same canvas + app instance); pause frame counter (1350/1.5 s → 0); heap 58 MB;
network timings; compact-viewport measurement (259×259 at 380 px); transparent stage
and click-through CSS.

Not performed: clicking through every state button in the browser, visual look review
(no screenshot taken), accessibility/performance audits, Windows/macOS verification,
desktop (Tauri) dragging, offline bundling. Those remain for the user to confirm.
