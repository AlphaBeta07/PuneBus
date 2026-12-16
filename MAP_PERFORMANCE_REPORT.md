# PuneBus Map Zoom Lag & Rendering Performance Optimization Report

**Project Directory:** `D:\PuneBus\pune-adaptation`  
**Live Application:** https://punebus.onrender.com/  
**Test Hardware / Browser Engine:** Windows 11 · Intel(R) UHD Graphics (`ANGLE Direct3D11 vs_5_0 ps_5_0`) · Playwright Chromium (`chromium-1248`) · FastAPI (`server/serve_pune.py`)  

---

## 1. Root Cause of Zoom Lag

Profiling and controlled layer-by-layer ablation on Desktop (`1440×900`, `1×` CPU) and constrained Mobile (`360×800`, `4×` CPU throttling via Chrome DevTools Protocol) isolated six concrete bottlenecks causing zoom stuttering, frame freezes, and main-thread saturation:

1. **Continuous CSS Paint/Layout Storm & Glass Backdrop Blurs (`assets/busmap/busmap.css`, `web/punebus_ui.css`):**
   - After splash hide (`#loading.done`), `#loading` remained in layout (`opacity: 0` without hiding/stopping animations), leaving four `#pxbus` keyframe animations (`pxroad`, `pxhop`, `pxspin` ×2) running indefinitely (`document.getAnimations()` reported 5 active animations).
   - `#live-pill .dot` animated `box-shadow` spread (`0 -> 7px`) via `@keyframes lpulse`, forcing continuous main-thread style/layout invalidations over a `backdrop-filter: blur(8px)` pill (`176` layouts / `176` style recalcs in `1.5s` idle on desktop; `106` layouts during zoom on 4×-CPU mobile).
   - Disabling `backdrop-filter` and continuous CSS animations in ablation raised 4×-CPU mobile wheel zoom from `15.4` → `23.1 FPS` (`+50%`) and dropped layout passes from `106` → `1`.

2. **DOM `MutationObserver` Reflow Thrashing on `pb-map-busy` (`web/pune_features.js`):**
   - `app.js` toggles `body.pb-map-busy` on `movestart`/`zoomstart`/`moveend`/`zoomend`. `layoutMutObs` in `web/pune_features.js` observed all `body[class]` mutations unconditionally and ran `syncLayoutMetrics()` (`getBoundingClientRect()` / `getComputedStyle()` reads + CSS custom property writes), contributing directly to `8,541` layout / `8,546` style recalculations in Desktop profiling and `37` JS CPU samples inside `getBoundingClientRect` during wheel zoom.

3. **Unoptimized MapLibre GeoJSON Transit Overlays & Collision Placement (`web/app.js`, `web/data/opt/`):**
   - Controlled ablation on `4×`-CPU mobile showed PuneBus GeoJSON layers alone accounted for `26` long frames (`>50ms`) and dropped FPS from `42.9` → `20.8–29.5 FPS`:
     - **`routes` line layer (`346` main routes, `22,613` vertices):** Used `'line-cap': 'round'` and `'line-join': 'round'` (multiplying WebGL line triangles across overlapping central-Pune corridors), `maxzoom: 15`, `tolerance: 0.5`, `buffer: 64`. Hiding `'routes'` alone jumped 4×-CPU mobile FPS from `30.2` → `42.0 FPS` and cut `>50ms` frames from `21` → `1`.
     - **`route-labels` symbol layer:** Evaluated line-placed collision detection across `346` routes starting at `z = 13.2` with `symbol-spacing: 260`, costing `~16 FPS` on warm mobile zoom (`56.6` → `72.6 FPS` when disabled).
     - **`stops` clustering (`4,214` points):** `clusterMaxZoom: 12` released all `4,214` unclustered circles into MapLibre at `z = 12.01`, adding `+23` long frames (`30.2` → `20.8 FPS`).
     - **`stop-sides` (`7,011` points in `opt/bus_stop_sides_map.geojson`):** Crossing `z = 14.8` fetched `1,345 KB` and pushed all `7,011` features via `.setData()` across the entire city at once, stalling script execution (`minFps` dropped `11.1` → `3.0 FPS` on 4×-CPU mobile).
     - **`routesFull()` eager background fetch:** `app.js` automatically fetched and parsed `2.50 MB` (`115,983` vertices) `pmpml_routes.geojson` `1.4s` after idle on non-low-end devices, inflating JS heap (`275.8 MB` peak on Desktop before cleanup).

4. **WebGL2 `live-gl` Per-Frame Buffer/Texture & VAO State Thrash (`web/live.js`, `web/iso.js`):**
   - Calling `update()` every `80–120ms` during zoom scanned `~1,256–1,360` vehicles, recalculated `stopsOf()` + `Math.hypot` per stationary bus, allocated template key strings, ran cast shadows and queue separation, and rasterized new canvas text labels with synchronous `gl.texSubImage2D` uploads mid-zoom.
   - Inside `glLayer.render()`, switching between `this.tex` and `labelAtlas.tex` within a single `SEGS_INST` VAO forced `gl.vertexAttribPointer` pointer rebinds and resets on every frame.
   - `live.js` ALSO had a duplicate unthrottled `map.on('moveend', ...)` listener outside `settleUpdate()`, plus high idle refresh (`33ms` desktop / `55ms` mobile at `z >= 13`) even when vehicles were stationary.
   - `BUSISO.atlas()` generated all `3` passenger crowd levels (`103` cells) even though `crowdOf()` always returns `null` (hardcoded `lvl = 1`), tripling atlas canvas size and GPU memory.

5. **High-DPR Fragment Overdraw on Touch Devices (`assets/busmap/busmap.js`):**
   - Mobile viewports (`dpr = 2.0–3.0`) rendered at `pixelRatio = 1.75` (`630×1400` canvas at `360×800`). Lowering mobile touch `pixelRatio` from `1.75` → `1.35` (`486×1080`, `~40%` fewer shaded pixels per frame across 80 layers + Satellite + Live-GL) in ablation improved 4×-CPU mobile FPS from `23.1` → `31.3+ FPS` while keeping vectors and sprites crisp.

6. **Cold Vector Tile Fetches & First-Visit Shader Compiles (`maplibre-gl` / `openmaptiles`):**
   - JS CPU profiling (`trace_mob.py`) captured `56` samples inside `getProgramParameter` and `274` samples in MapLibre symbol placement (`intersects`, `updateBucketOpacities`, `_updatePlacement`) when zooming rapidly for the first time across `z = 11..16` before intermediate `.pbf` requests could be canceled.

---

## 2. Files Modified

All source datasets under `web/data/` (`pmpml_routes.geojson`, `routes_lite.geojson`, `bus_stops.geojson`, `bus_stop_sides.geojson`, `bus_termini.geojson`, `metro_lines.geojson`, `metro_stations.geojson`, `seg_geo.json`) remain completely untouched.

| File | Role of Changes |
|---|---|
| `server/build_opt_map_data.py` | Generates trimmed `opt/routes_map.geojson` (`main=1` simplified) and new compact `opt/routes_all_map.geojson` (`4.0m` DP, all 689 workings for lazy loading); keeps `opt/seg_geo_map.json` (`5.0m` DP) and 5-decimal coords. |
| `web/data/opt/*` | Regenerated derived datasets (`routes_map.geojson`, `routes_all_map.geojson`, `routes_meta.json`, `bus_stops_map.geojson`, `bus_stop_sides_map.geojson`, `seg_geo_map.json`). |
| `assets/busmap/busmap.js` | Tuned `BUSMAP.pixelRatio()` adaptive caps (`low: 1.0`, `touch mid/high: 1.25/1.35`, `desktop mid/high: 1.5/1.75`). |
| `assets/busmap/busmap.css` | Hid `#loading.done` (`visibility: hidden`, stopped `#pxbus` keyframes); converted `#live-pill .dot` pulse from CPU `box-shadow` to GPU `transform`/`opacity` on `::after` and paused during `pb-map-busy`. |
| `web/punebus_ui.css` | Extended `body.pb-map-busy` blur suspension across `#panel`, `#lv-strip .lv-drop`, `.pb-ac-list`; replaced continuous mobile/coarse glass `backdrop-filter` with lightweight high-contrast translucent surfaces (`0.94` alpha). |
| `web/pune_features.js` | Ignored `pb-map-busy`-only `document.body` `class` mutations in `layoutMutObs` to eliminate zoom start/end reflows. |
| `web/app.js` | Enabled `cancelPendingTileRequestsWhileZooming: true` & `refreshExpiredTiles: false`; tuned `routes` source (`maxzoom: 13`, `tolerance: 3.0`, `buffer: 8`) & `butt`/`miter` line geometry; raised `stops` clustering to `clusterMaxZoom: 13, clusterRadius: 42`; adjusted `route-labels`/`termini-pins` collision settings; added `0.02°` spatial grid + settled viewport bbox slicing for `stop-sides`; made `routesFull()` lazy on demand (`opt/routes_all_map.geojson`); hid `#loading` (`display: none`) after fade. |
| `web/live.js` | Passed `{ crowds: [1] }` to `BUSISO.atlas`; precomputed `ST_KEYS`; added GPU `u_sprScale` uniform to `VS`/`VS_INST`; split GPU labels into dedicated `lblBuf` + `vaoLabels` (eliminating per-frame `vertexAttribPointer` rebinds); suppressed `texSubImage2D` label uploads, shadows, `separate()`, and redundant `update()` calls during active zoom/pan (`13.1` threshold + `150ms` settle debounce); cached parked-stop proximity (`5s` TTL); relaxed stationary idle tick interval (`180–240ms`); wired `ensureFullRoutes()` fallback in `showBusRoute()`. |
| `web/iso.js` | Added optional `opts.crowds` filter to `BUSISO.atlas()` so unused crowd levels (`0` and `2`) are skipped cleanly when `{ crowds: [1] }` is requested. |
| `web/traffic.js` | Updated `traffic` GeoJSON source to `maxzoom: 14, tolerance: 2.0, buffer: 16` and `butt`/`miter` background line caps/joins. |
| `web/index.html` | Removed unused `../assets/busmap/cables.js?v=4b` script parse overhead; bumped version query parameters on updated assets. |
| `web/sw.js` | Bumped Service Worker cache version `pmpml-v16` → `pmpml-v17`. |

---

## 3. Optimizations Implemented

1. **MapLibre Rendering & Tiling:**
   - Added `cancelPendingTileRequestsWhileZooming: true` and `refreshExpiredTiles: false` on the MapLibre instance (`web/app.js`) so rapid scroll/pinch skips obsolete mid-zoom `.pbf` requests.
   - Reduced `routes` source tile pressure (`maxzoom: 13, tolerance: 3.0, buffer: 8`) and switched background `routes` paint geometry from `'round'/'round'` to `'butt'/'miter'` (while preserving `'round'` caps/joins on `sel-line`, `sel-glow`, and `metro`).
   - Reduced cross-layer symbol collision churn by raising `route-labels` `minzoom` (`13.5` Transit / `14.2` Default), `symbol-spacing: 520`, `symbol-avoid-edges: true`, `text-padding: 14`, and adding `'icon-ignore-placement': true` on `termini-pins` (`minzoom: 11.5`).

2. **Bus Stops Clustering & `stop-sides` Spatial Viewport Slicing:**
   - Increased `stops` source clustering to `clusterMaxZoom: 13, clusterRadius: 42` (`stop-clusters`/`stop-cluster-count` `maxzoom: 13.8`, individual `stops` `minzoom: 13.0` Default / `12.2` Transit).
   - Indexed `7,011` `stop-sides` bays into a `0.02°` spatial hash (`buildStopSidesGrid`), updating the `stop-sides` source only when `z >= 14.6` and motion has settled (`360ms` debounce) with only the padded visible viewport subset (`~80–150` bays instead of `7,011`), and clearing to `0` features below `z = 14.6`.

3. **Custom WebGL2 Bus Renderer (`live.js` & `iso.js`):**
   - Reduced generated sprite atlas from `103` cells (`3` crowd levels × `16` headings × `2` liveries + extras) to `39` cells (`1` active crowd level).
   - Split GPU route labels into a dedicated WebGL2 `lblBuf` + `vaoLabels`, reducing Draw Pass 2 to two clean VAO bindings with zero per-frame `vertexAttribPointer` resets.
   - Added uniform `u_sprScale` in vertex shaders `VS` and `VS_INST` so already-uploaded GPU bus instances scale smoothly across zoom gestures at full compositor FPS without rebuilding buffers (`ibuf`/`vbuf`) or calling `gl.texSubImage2D` mid-zoom.
   - Eliminated stationary-bus `stopsOf()` scans on every frame via a `5s` cache (`_sleepAt`), precomputed `ST_KEYS`, tightened offscreen culling (`padFrac: 0.08` at `z >= 13`), removed the duplicate `moveend` listener, and relaxed stationary `interval()` to `180–240ms` (while preserving `16–20ms` 60 FPS target for entrance intro animations and `33–65ms` while vehicles are moving).

4. **CSS / DOM Main-Thread Relief & Adaptive Touch DPR:**
   - Fixed `#loading.done` and replaced `#live-pill .dot` `box-shadow` keyframes with compositor-only `transform`/`opacity`.
   - Filtered `pb-map-busy`-only class toggles out of `layoutMutObs` in `web/pune_features.js`.
   - Capped mobile touch `pixelRatio` at `1.25` (mid) / `1.35` (high) instead of `1.5` / `1.75` (`assets/busmap/busmap.js`) and replaced heavy touch `backdrop-filter: blur(22px)` with opaque-glass styling on mobile.

---

## 4. Before-and-After FPS Measurements

> **Measurement Note:** `diag_fast.py` uses identical fixed evaluation scripts (returning `;` void instead of serializing `MapLibre.Map`) for both Baseline and After runs across Desktop (`1×` CPU) and Mobile (`360×800`, `4×` CPU throttling). `profile_map_perf.py` measures unthrottled Chromium performance across Desktop + all 5 mobile viewports (`wheel`, `pan`, `pinch/ease`). Note that in the *baseline* `profile_map_perf.py` run on `desktop_1440x900`, the `ease` phase had a profiler evaluation bug (`jumpTo`/`easeTo` returned `this`, inflating `cdp_delta.ScriptDurationMs`/heap before fix), whereas `wheel` and `pan` measurements were clean; `diag_fast.py` provides the exact apples-to-apples Desktop `easeTo` comparison (`89.9` → `118.0 FPS`).

### A. Controlled Before vs. After Benchmark (`diag_fast.py`)

| Environment | Operation | Before Avg FPS | After Avg FPS | Speedup | Before Min FPS | After Min FPS | Before `>50ms` Frames | After `>50ms` Frames |
|---|---|---|---|---|---|---|---|---|
| **Desktop `1440×900` (`1×` CPU, `dpr=1.0`)** | Idle (`1.5s`) | `112.4` | **`144.1`** | `+28.2%` | `13.1` | **`114.9`** | `1` | **`0`** |
| **Desktop `1440×900` (`1×` CPU)** | Mouse Wheel Zoom (`11.2→16.2→11.2`) | `83.0` | **`133.3`** | **`+60.6%`** | `16.0` | **`24.0`** | `2` | **`1`** |
| **Desktop `1440×900` (`1×` CPU)** | Smooth `easeTo` Zoom (`11.2→16.2→11.2`) | `89.9` | **`118.0`** | `+31.3%` | `24.1` | **`47.6`** | `0` | **`0`** |
| **Desktop `1440×900` (`1×` CPU)** | Drag Pan (`z=14.2`) | `88.2` | **`142.9`** | **`+62.0%`** | `8.5` | **`71.4`** | `3` | **`0`** |
| **Desktop `1440×900` (`1×` CPU)** | Satellite Zoom (`12→16→12`) | `48.7` | **`133.7`** | **`+174.5%`** | `23.7` | **`47.6`** | `0` | **`1`** |
| **Mobile `360×800` (`4×` CPU, `dpr=2.0`)** | Idle (`1.5s`) | `70.4` | **`139.5`** | **`+98.2%`** | `5.1` | **`48.1`** | `4` | **`0`** |
| **Mobile `360×800` (`4×` CPU)** | Mouse Wheel Zoom (`11.2→16.2→11.2`) | `16.5` | **`66.3`** | **`+301.8%`** | `2.2` | **`11.1`** | `66` | **`1`** |
| **Mobile `360×800` (`4×` CPU)** | Smooth `easeTo` Zoom (`11.2→16.2→11.2`) | `15.6` | **`48.2`** | **`+209.0%`** | `4.8` | **`18.1`** | `15` | **`1`** |
| **Mobile `360×800` (`4×` CPU)** | Drag Pan (`z=14.2`) | `24.6` | **`100.9`** | **`+310.2%`** | `3.8` | **`16.0`** | `34` | **`2`** |
| **Mobile `360×800` (`4×` CPU)** | Satellite Zoom (`12→16→12`) | `9.4` | **`47.7`** | **`+407.4%`** | `4.2` | **`16.0`** | `16` | **`2`** |

### B. Full 6-Viewport Suite (`profile_map_perf.py`, unthrottled Chromium)

| Viewport (`devicePixelRatio` → used) | Wheel FPS (`Before → After`) | Wheel Min FPS (`Before → After`) | Pan FPS (`Before → After`) | Pinch / Ease FPS (`Before → After`) | Layout / Style Count (`Before → After`) | Active Sources / Layers / DOM Markers | Network Reqs During Wheel (`After`) |
|---|---|---|---|---|---|---|---|
| **Desktop `1440×900`** (`1 → 1`) | `120.0 → 133.0` | `28.8 → 29.0` | `136.2 → 142.6` | `141.7 → 122.0` *(see note)* | `8,541/8,546 → 5/69` | `14 / 80 / 0` | `35` tiles (`0` local) |
| **Mobile `360×800`** (`1.75 → 1.35`) | `142.6 → 142.9` | `70.9 → 71.9` | `143.7 → 144.2` | `143.3 → 142.4` | `1,255/1,270 → 0/78` | `14 / 80 / 0` | `12` tiles (`0` local) |
| **Mobile `375×812`** (`1.75 → 1.35`) | `139.0 → 143.8` | `47.8 → 71.9` | `144.1 → 144.1` | `142.9 → 144.1` | `1,263/1,278 → 0/75` | `14 / 80 / 0` | `14` tiles (`0` local) |
| **Mobile `390×844`** (`1.75 → 1.35`) | `142.3 → 143.2` | `48.1 → 71.9` | `143.3 → 144.1` | `141.6 → 143.3` | `1,273/1,291 → 0/80` | `14 / 80 / 0` | `5` tiles (`0` local) |
| **Mobile `412×915`** (`1.75 → 1.35`) | `143.2 → 141.7` | `48.1 → 70.9` | `143.0 → 144.1` | `144.2 → 143.3` | `1,283/1,299 → 0/77` | `14 / 80 / 0` | `8` tiles (`0` local) |
| **Mobile `430×932`** (`1.75 → 1.35`) | `141.4 → 142.0` | `47.8 → 71.4` | `143.8 → 144.1` | `141.2 → 142.0` | `1,266/1,283 → 0/78` | `14 / 80 / 0` | `7` tiles (`0` local) |

*(Note: After optimization, `pmpml_routes.geojson` (`2.50 MB`) and eager `bus_stop_sides_map.geojson` (`7,011` points) were completely eliminated from initial boot & citywide zoom (`setDataDuringZoom: []`).)*

---

## 5. CPU & GPU Bottlenecks Resolved

- **Main-Thread Layout & Style Recalc:** Eliminated per-frame CSS `box-shadow` paint invalidation and `pb-map-busy`-triggered `MutationObserver` DOM reads; `LayoutCount` during full zoom+pan sweeps dropped `1,255–1,283` → **`0`** on every mobile viewport (`8,541` → **`5`** on Desktop).
- **Script Execution Time (`ScriptDuration` in `diag_fast.py`):**
  - Desktop wheel zoom script time dropped `425ms` → **`106ms`** (`4.0×` reduction); ease zoom dropped `191ms` → **`86ms`**; pan dropped `237ms` → **`63ms`**.
  - Mobile (`4×` CPU) wheel zoom script time dropped `1,113ms` → **`166ms`** (`6.7×` reduction); pan dropped `888ms` → **`158ms`** (`5.6×` reduction).
- **Task Saturation (`TaskDuration`):**
  - Mobile (`4×` CPU) wheel task duration dropped `6,798ms` → **`3,104ms`** (`2.2×`), pan task duration dropped `4,291ms` → **`1,396ms`** (`3.1×`), and idle task duration dropped `1,277ms` → **`496ms`** (`2.6×`).

---

## 6. GeoJSON Optimization Results

| Asset | Purpose | Source / Prior Derived Metrics | Optimized Derived Metrics | Notes |
|---|---|---|---|---|
| `web/data/opt/routes_map.geojson` | Background `routes` layer (`main=1`) | Raw `pmpml_routes.geojson`: `2,560,005 B` (`2,500 KB`), `689` feats, `115,983` verts · Prior opt: `501,880 B` (`490.1 KB`), `346` feats | **`495,262 B` (`483.7 KB`)**, `346` feats, `22,613` verts | Stripped redundant `category`; rendered via `'butt'/'miter'` + MapLibre `maxzoom: 13, tolerance: 3.0, buffer: 8`; exact full route loads on `'sel'` source when clicked. |
| `web/data/opt/routes_all_map.geojson` *(new)* | Lazy non-main working geometries (`routesFull()`) | Raw `pmpml_routes.geojson`: `2,560,005 B`, `115,983` verts (eagerly fetched at boot!) | **`1,933,282 B` (`1,888.0 KB`)**, `689` feats, `88,751` verts (`4m` DP) | **Loaded lazily only on demand** when clicking a non-main route variant or unmatched working; `0 B` transferred during boot or normal zooming. |
| `web/data/opt/routes_meta.json` | Route metadata & search index | `123,989 B` (`121.1 KB`), `689` entries | `123,989 B` | Populates `ROUTE_IDX` & Explore search immediately without waiting for `pmpml_routes.geojson`. |
| `web/data/opt/bus_stops_map.geojson` | Stop circles & clusters (`stops` source) | Raw `bus_stops.geojson`: `897,787 B` (`876.7 KB`) | `837,851 B` (`818.2 KB`), `4,214` verts | Clustered up to `clusterMaxZoom: 13, clusterRadius: 42`; slimmed `{ _i, 'Stop Name' }` properties uploaded to MapLibre workers. |
| `web/data/opt/bus_stop_sides_map.geojson` | Directional bay icons/labels (`stop-sides`) | Raw `bus_stop_sides.geojson`: `1,566,381 B`; uploaded all `7,011` verts to MapLibre at once | `1,345,279 B`, **`129` viewport-sliced features at `z=15.8`** (`0` below `z=14.6`) | `0.02°` spatial index + `360ms` settled `moveend` update slashes worker tiling & symbol collisions by **`~98%`**. |
| `web/data/opt/seg_geo_map.json` | Traffic speed overlay (`traffic` source) | Raw `seg_geo.json`: `2,017,436 B` | `1,972,974 B` (`1,926.7 KB`), `9,015` feats, `52,069` verts | Combined with MapLibre `maxzoom: 14, tolerance: 2.0, buffer: 16` + `'butt'/'miter'` lines (`62.8 FPS` under 4× CPU zoom). |

---

## 7. WebGL2 Optimization Results (`live-gl` & `iso.js`)

| Metric | Before | After | Change |
|---|---|---|---|
| **3D Bus Atlas Cells Built (`BUSISO.atlas`)** | `103` cells (`2×16×3 + 7`) | **`39` cells** (`2×16×1 + 7`) | **`-62.1%` sprite cells / GPU texture size** |
| **Per-Frame `vertexAttribPointer` Rebinds (Labels)** | `12` calls/frame whenever labels visible | **`0` calls/frame** (`vaoInst` + `vaoLabels` split) | Eliminated attribute pointer churn |
| **Desktop `glLayer.render` Cost (`ease_11_16_11`)** | `91.2 ms` (`168` calls) | **`9.3 ms`** (`215` calls) | **`9.8×` faster (`0.043ms/call`)** |
| **Desktop `glLayer.render` Cost (`pan_z14.2`)** | `49.7 ms` (`93` calls) | **`4.3 ms`** (`78` calls) | **`11.6×` faster (`0.055ms/call`)** |
| **Desktop `glLayer.render` Cost (`sat_ease_16_12`)** | `58.7 ms` (`102` calls) | **`9.7 ms`** (`258` calls) | **`6.1×` faster (`0.038ms/call`)** |
| **Mobile 4×-CPU `glLayer.render` Cost (`pan_z14.2`)** | `83.7 ms` (`60` calls) | **`17.9 ms`** (`63` calls) | **`4.7×` faster** |
| **Mid-Zoom CPU `update()` / `texSubImage2D`** | Triggered every `80–120ms` + canvas label upload mid-zoom | GPU uniform `u_sprScale` scales existing instances; at most single `z=13.1` transition refresh + `0` `texSubImage2D` during zoom/pan | Eliminated zoom texture-upload stalls |

---

## 8. Mobile Performance Results

All five mobile viewports (`360×800`, `375×812`, `390×844`, `412×915`, `430×932`) were verified via `profile_map_perf.py --tag optimized` (unthrottled) and `regression_map_perf.py` (including `360×800` at `4×` CPU throttling):

- **Unthrottled Mobile (`360×800` – `430×932`):**
  - Mouse-wheel zoom: `141.7 – 143.8 FPS` avg, `70.9 – 71.9 FPS` min (up from `47.8 – 48.1 FPS` min on `375..430px` viewports), `0` long frames (`>50ms`).
  - Pan & Touch Pinch Zoom: `144.1 – 144.2 FPS` avg pan, `142.0 – 144.1 FPS` avg pinch (`69.9 – 137.0 FPS` min), `LayoutCount = 0`.
  - Mobile responsiveness checks: `0` horizontal overflow (`scrollWidth <= innerWidth`), floating bottom navigation bar (`#pb-bnav`) visible, WebGL `live-gl` active, `0` page errors across all 5 viewports.
- **Constrained Mobile (`360×800`, `4×` CPU Throttling):**
  - Wheel zoom: **`66.3 FPS`** avg (vs `16.5 FPS` before), `1` frame `>50ms` (vs `66` before).
  - Ease zoom (`11.2↔16.2`): **`48.2 FPS`** avg (vs `15.6 FPS` before), `min 18.1 FPS`.
  - Pan (`z=14.2`): **`100.9 FPS`** avg (vs `24.6 FPS` before).
  - Touch Pinch zoom (`11.4↔16.2`): **`102.1 FPS`** avg (`min 18.0 FPS`, `2` frames `>50ms`).
  - Satellite mode zoom (`12↔16`): **`47.7 FPS`** avg (vs `9.4 FPS` before).
  - Traffic overlay zoom (`12↔15.5`, `9,015` segments source active): **`62.8 FPS`** avg (`min 18.1 FPS`, `1` frame `>50ms`).

---

## 9. Regression Test Results

| Check Suite | Scope Tested | Outcome | Observed Evidence |
|---|---|---|---|
| **Backend Unit & API Suite** | `python -m pytest -v tests/test_pune_adaptation.py` (GTFS, official fares, Chartr live probe/freshness state machine, `/health`, multimodal corridors, geocoding, security headers) | **PASS (`24 / 24`)** | `24 passed in 95.13s`, 0 skipped, 0 failures. |
| **JavaScript Syntax Checks** | `node --check` on `web/app.js`, `web/live.js`, `web/iso.js`, `web/traffic.js`, `web/pune_features.js`, `web/sw.js`, `assets/busmap/busmap.js` | **PASS (`7 / 7`)** | Exit code `0` (`SYNTAX_OK`). |
| **Boot & 2.7s Entrance Bus Animation** | `live-gl` active, `#live-pill` shown, `140` buses animated along routes (`progress: 0.295` at 0.9s), `#loading` cleanly hidden, `346` routes / `4,214` stops loaded | **PASS** | Verified in `regression_map_perf.py`. |
| **Map Zoom (`+/-`, Wheel, Pinch) & Pan** | Desktop `+` button (`z: 10.8 → 11.8`), wheel (`→ 13.46`), pan (`Δlng: 0.00751`), mobile 4×-CPU pinch | **PASS** | Verified in `regression_map_perf.py`. |
| **Map Styles (Default / Satellite / Transit / Traffic)** | Style switches preserve `routes` + `live-gl`, toggle `sat-imagery`, toggle `traffic` layer & `#traffic-card` cleanly | **PASS** | All 4 styles verified active with expected layers. |
| **Stops, Clusters, Viewport Stop Bays, Live 3D Bus & Metro** | Stop click (`Suncity`), `stop-sides` sliced to `129` visible bays at `z=15.8`, live bus card (`329 → Siddhanta College Sudumbare`, 3D `lv-hero` portrait), Metro station queryable | **PASS** | Verified in `regression_map_perf.py`. |
| **Multimodal Journey & Selected-Route Isolation + Clear Map** | `Swargate Bus Stand → Hinjawadi Phase 1` (`BUS + METRO + WALK`, `8` journeys), switching `index 0 → 1` updates isolated overlays (`routes` dimmed `0.06`, `pb-walk` active), `clearJourneyLayers()` clears `0` markers / `0` journey features & restores base opacity | **PASS** | Verified in `regression_map_perf.py`. |
| **PWA & Console/Network Health** | Valid `manifest.webmanifest`, `sw.js` (`pmpml-v17`) registered, `0` console errors, `0` uncaught page errors, `0` failed local requests | **PASS** | `OVERALL_REGRESSION: PASS` in `regression_map_perf.py`. |

---

## 10. Remaining Performance Limitations

1. **Cold External Vector/Raster Tile & First-Visit Shader Compilation:** On an empty browser cache zoomed quickly across `z = 11..16` for the first time, OpenFreeMap `.pbf` vector tile decoding (`54` basemap layers) and Esri Satellite `256px` raster imagery still trigger one-time MapLibre shader compilations (`getProgramParameter`) and worker transfers, which can produce occasional `60–90ms` single-frame dips on constrained `4×`-CPU mobile devices (`11.1 FPS` worst single wheel frame vs `18–24 FPS` once warmed).
2. **Dense Base Style Layer Count (`54` OpenFreeMap layers):** Preserving full streets, buildings, water, green spaces, and labels in OpenFreeMap `positron` sets an inherent floor (`~43–88 FPS` on `4×`-CPU mobile basemap alone). Further gains would require self-hosting a custom pre-simplified Pune `.mbtiles`/PMTiles basemap bundle (outside current static deployment scope).
3. **Browser Profiling Environment:** Playwright tests executed on Windows Chromium (`Intel UHD` via ANGLE Direct3D11) using Chrome DevTools `4×` CPU throttling to approximate mid-range mobile SoCs rather than physical low-end Android hardware over mobile networks; real device thermal throttling and cellular latency can cause higher variance on initial tile downloads.
