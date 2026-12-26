# Architecture — Top Picks (automatic photo selection)

## Executive summary

Top Picks turns a folder of photos into a folder of best shots. It never
asks anyone — human or AI — to look at every photo. A five-stage funnel
(group → measure → finalists → pick → reframe) applies cheap tests to
everything and expensive attention only to finalists. Originals are
read-only throughout; every output is a copy in a separate folder.

## The funnel

```text
  ALL PHOTOS            e.g. 673 (pilot) ... 300,000 (library)
      │
  1 GROUP        timestamps only, no decoding.
      │          gap > 60s = new scene/burst session
      ▼
  ~100s of groups
      │
  2 MEASURE      thumbnail metrics in parallel, SQLite-cached:
      │          sharpness, exposure, clipping, phash, faces/eyes
      ▼
  measured groups (phash splits mixed scenes)
      │
  3 FINALISTS    ranked within group; top 3 named per group
      │
  4 PICK         best frame per group + contact sheet for review
      │          (review cost = groups, not photos)
      ▼
  picks (copies)
      │
  5 REFRAME      full-res decode of picks only; cropped copies
      ▼
  OUTPUT FOLDER  picks/ reframed/ contact_sheets/ report.md
```

## Components

| Module | Responsibility |
|---|---|
| `grouping.py` | Scan a folder; capture time from EXIF (fallback mtime); split on time gaps; load external groups/inventory JSON |
| `metrics.py` | Thumbnail decode (JPEG draft mode), sharpness/exposure/contrast/colour, DCT perceptual hash + dHash, file fingerprint |
| `faces.py` | Optional OpenCV Haar face/eye detection → blink signal; graceful no-op without OpenCV |
| `index.py` | SQLite cache of metrics keyed by fingerprint (size+mtime+head/tail hash); resumable, incremental |
| `scoring.py` | Within-group z-score ranking with weights (eyes > sharpness > exposure > clipping); phash sub-group splitting |
| `contact_sheet.py` | One labelled sheet per group, pick outlined — the human/AI review surface |
| `reframe.py` | Subject box (faces, else gradient saliency), rule-of-thirds crop, copies only, refuses input folder as output |
| `pipeline.py` | Orchestrates the funnel, parallel workers, report generation |
| `cli.py` | `top-picks <input> --out <output>` plus advanced `group`/`run` |

## Data flow

```text
input folder (read-only)
   │  filenames + EXIF/mtime
   ▼
groups ──► thumbnail metrics ──► SQLite index (cache)
                │                        ▲
                ▼                        │ re-runs hit cache
        ranked finalists ──► contact sheets (review)
                │
                ▼
        picks ──► copy to picks/ ──► reframe ──► reframed/
                │
                └──► report.md / report.json
```

## Scaling to 100k+ photos

- **Thumbnail-first.** Triage decodes at ≤1024px using JPEG draft mode;
  full-resolution files (and RAW) are touched only for final picks.
  Per-photo triage is a small decode plus a few NumPy passes — roughly
  150–300 ms of CPU measured, so 673 photos take a few minutes and
  300k photos ≈ 12–25 core-hours — an overnight first index across
  parallel workers, then incremental forever after.
- **Incremental & resumable.** Metrics are cached in SQLite by file
  fingerprint. Re-runs and resumed runs skip finished photos; adding a
  new trip to a huge library costs only the new photos.
- **Parallel workers.** `--workers N` fans measurement across processes.
- **Attention proportional to groups.** Classical metrics do the bulk
  ranking. Human/vision-model review happens on per-group contact sheets
  or top-3 finalists — a 300k library might mean ~30k sheets worst case,
  and in practice only close-call groups need eyes at all.
- **Memory-flat.** Photos are processed one thumbnail at a time per
  worker; nothing loads the library into RAM.

## Safety rules

- Input folder is read-only; the CLI refuses `--out` equal to the input.
- Reframing writes copies and refuses the input folder as its target.
- Nothing is moved or deleted, ever. Picks are copies; losers stay put.
- Unreadable files are recorded in the report, not fatal.

## Known limits / future work

- Haar face detection misses profile/turned faces; a DNN detector
  (YuNet/MediaPipe) can slot into `faces.py` behind the same interface.
- Ranking weights are hand-tuned; a learned ranker could train on
  accepted/rejected picks from contact-sheet review.
- RAW-only libraries need embedded-preview extraction as a stage-2 input.
- Semantic grouping (same person/event across days) is out of scope;
  this tool answers "best frame of this burst/scene", not "best photos
  of one person this year" — though its index is a good substrate for that.

## UI roadmap: one engine, three shells

The CLI is the first shell, not the product. The product is the engine;
every interface is a thin shell over it:

```text
                 ┌────────────────────────────────────────────┐
                 │  ENGINE  (photo_best_pick library)          │
                 │  sources → group → measure → rank → pick    │
                 │  → reframe · SQLite index · review state    │
                 └───────▲───────────────▲──────────────▲─────┘
                         │ Python API    │ HTTP/JSON    │ HTTP/JSON
                    ┌────┴───┐     ┌─────┴──────┐  ┌────┴─────────┐
                    │  CLI   │     │ Local web  │  │ Desktop app  │
                    │ (today)│     │ UI (serve) │  │ (wrapper)    │
                    └────────┘     └────────────┘  └──────────────┘
                                              same web UI, hosted ──► web tier
```

One web UI codebase serves three of the four shells. That is the whole
strategy: build the review experience once, in the browser, then wrap it
for desktop and (later) host it. A native-widget UI (PySide/Qt, WinUI,
SwiftUI) would have to be built twice — once for desktop, once again for
web — so it is explicitly not the plan.

### Engine work that comes first (Phase 0) — ✅ built (v0.2.0)

`pipeline.run()` was already library-shaped, but a UI needs more than a
blocking call that returns a report. Phase 0 delivered, in `engine.py` /
`sources.py`:

- **Job API with progress events** — `Engine.run(source, options,
  on_progress, cancel)` emits per-stage `ProgressEvent`s (scan/group/
  measure/rank/export/done, with cache counts); a `CancelToken` stops
  cleanly between photos and the SQLite cache makes re-running a resume.
  The CLI prints the same events the web UI polls.
- **Review state in the index** — pick overrides persisted in SQLite
  (`overrides` table) next to the metrics cache, so review survives
  restarts and re-runs respect human decisions. Reports carry both
  `engine_pick` and the effective `pick`.
- **Thumbnail service** — `Engine.thumbnail_bytes(name, size)` serves
  disk-cached JPEG thumbnails by photo name (names resolve only against
  the current run — no path traversal); the UI never decodes originals
  to draw a grid.
- **Reframe as data** — `crop_rectangle()` returns a relative crop rect
  (aspect + tightness adjustable) for UI preview/nudge; `apply_crop()`
  writes the copy only on export.
- **Source abstraction** (below) — `sources.py`: the engine consumes
  `PhotoRecord`s + thumbnail/full-res fetchers from a connector, not a
  folder path. `LocalFolderSource` is the reference implementation.

### Phase 1 — local web UI — ✅ built (v0.2.0)

`top-picks serve` (`server.py` + `webui.py`): stdlib-only HTTP server —
no framework, because the surface is one page plus a few JSON endpoints
on localhost and install weight matters more than routing sugar.
Progress is polled (`GET /api/state`), not SSE: coarse updates, robust
everywhere. Binds `127.0.0.1` by default since it serves thumbnails.
Endpoints: `/api/sources`, `/api/run`, `/api/cancel`, `/api/state`,
`/api/groups`, `/api/thumb`, `/api/reframe` (GET preview rect / POST
save copy), `/api/override`, `/api/export`. One job at a time; the page
is a single self-contained HTML file with no build step — the same page
the desktop wrapper will show.

### What the UI must do

1. **Pick a source** — local folder, or a cloud source (below); choose
   output folder; originals-untouched stated up front.
2. **Scanning progress** — stage-by-stage progress with counts, cache
   hits, cancel/resume; a 300k library must feel alive, not hung.
3. **Groups grid** — one card per group: pick thumbnail, frame count,
   date, confidence/close-call flag; filter to close calls only.
4. **Group detail** — finalists side by side with scores and plain-English
   reasons ("eyes open, sharpest"), winner highlighted, one click to
   override the pick; keyboard-first (arrows + Enter) for fast review.
5. **Reframe preview** — before/after with the crop box, aspect-ratio
   choices, nudge/zoom, accept or skip per pick.
6. **Export** — writes picks/ + reframed/ + report to the output folder
   (or uploads an album back to the source, where the API allows);
   summary of what was written, originals untouched.

### Desktop options, honestly

The uncomfortable fact first: **Python packaging dominates**. However the
shell is built, the engine ships as a PyInstaller bundle (Pillow + NumPy,
+ OpenCV if face detection is included) of roughly 80–200 MB. Shell
choices move the total by tens of MB, not orders of magnitude.

| Option | How it works | Effort | Size | Verdict |
|---|---|---|---|---|
| **Local web UI** (`top-picks serve`) | Engine serves the web UI on localhost; opens the default browser | Lowest — it *is* Phase 1 | 0 extra | Ship first; works on Windows/Mac/Linux today, no installer |
| **PyWebView** | Python app window using the OS webview (WebView2/WKWebView), engine in-process | Low; pure Python, no Rust/Node | PyInstaller bundle only | Pragmatic desktop v1; weaker auto-update/polish story |
| **Tauri** | Rust shell + system webview; engine as a PyInstaller **sidecar** process | Medium; Rust toolchain, sidecar lifecycle/IPC, but best-in-class updater and native menus | Shell ~10 MB + sidecar (size advantage mostly evaporates) | Best *product* shell once desktop matters |
| **Electron** | Chromium + Node shell, engine as sidecar | Medium; mature, huge ecosystem | +150 MB Chromium on top of sidecar | Only if the team is JS-first; no advantage here |
| **PySide6/Qt** | Native widgets, engine in-process | Medium-high; a second UI to build and maintain | PyInstaller + Qt (~100 MB+) | Rejected: duplicates the web UI instead of reusing it |

**Signing is the real desktop cost, not the shell.** Unsigned installers
trigger Windows SmartScreen and macOS Gatekeeper warnings that most users
will not click through. Doing it properly means: a Windows code-signing
certificate (OV ~hundreds of USD/year, plus SmartScreen reputation that
builds over downloads; EV costs more and skips the reputation wait), an
Apple Developer account (USD 99/year) with notarization and hardened
runtime for every Mac build, and a CI matrix (GitHub Actions:
Windows x64, macOS Apple Silicon + Intel) producing signed installers and
auto-update feeds per release. Budget for this as a recurring line item,
not a one-off. Until then, `top-picks serve` plus a PyWebView build for
early adopters is the honest offering, with the unsigned-installer
warning documented rather than hidden.

### Web options, honestly

**Local-first is the default; hosted is a later tier.** The reason is
arithmetic, not ideology. A serious library is hundreds of GB, much of it
RAW. Hosted processing means uploading all of it (hours to days on home
uplinks), paying to store and re-download it, running CPU-heavy triage on
rented machines, and asking users to hand family photos to a server —
privacy, breach surface, and data-deletion obligations included. The
engine's whole design (thumbnail-first, cache, incremental) exists to
avoid moving bytes; a hosted-first product would move all of them.

What hosted *is* good for, in order:

1. **Hosted review, local engine (the hybrid).** The desktop/local app
   crunches; only thumbnails, contact sheets, and review state sync up
   (megabytes, not gigabytes). Review picks on a phone, share a
   close-call group with family, override from anywhere. This is the
   first web tier worth building.
2. **Hosted processing for small batches.** A trip folder or a phone
   dump (hundreds of photos, a few GB) uploaded for one run. Feasible
   with accounts, quotas, and aggressive auto-deletion; a paid tier if
   demand shows up.
3. **In-browser processing (research).** File System Access API +
   WASM image code could triage without any upload, but it is
   Chromium-only today, memory-constrained, and a second engine
   implementation. Watch, don't build yet.

### Sources: where photos come from

A **source connector** feeds the same engine. Interface: enumerate photo
records (id, name, capture time, size), fetch a thumbnail (≤1024px) for
triage, fetch full-res only for picks/reframes, and optionally write an
export album back. The funnel already works this way internally —
metadata first, thumbnails for measurement, full-res only at the end —
so a cloud library never needs to be downloaded wholesale: triage moves
thumbnails (~100–300 KB each), and only the ~1-in-7 picks move at full
size. Connectors cache into the same SQLite index, keyed by source id +
file fingerprint, so cloud re-runs are incremental too.

| Source | Route | Limits, accurately | Sequence |
|---|---|---|---|
| **Local folder** | Filesystem (today); also covers synced folders | None | ✅ Done — first |
| **Google Drive** | Drive API + OAuth; list/search, thumbnail links, ranged download | Full access to the user's Drive with consent; OAuth app verification needed for public launch (sensitive scopes) | Next — best API of the cloud set |
| **OneDrive** | Microsoft Graph + OAuth; drive items, thumbnails endpoint | Full access with consent; personal vs work/school accounts differ | After Drive — same shape, second implementation |
| **Google Photos** | **Picker API** for existing photos; Library API for app-created albums (export target) | Since **Mar 31, 2025** the Library API only sees albums/media **created by the app itself** — whole-library browsing/search and shared albums were removed. Existing photos are reachable only through the Picker: the user interactively selects items (up to ~2,000 per session, download URLs short-lived), so "point it at my whole library/album and walk away" is not possible via API. Fallbacks: user downloads an album (zip) or Google Takeout export, then it's a local folder | Picker flow after Drive/OneDrive; album-zip/Takeout works today via local folder |
| **iCloud** | No public API for iCloud Photos | Apple offers no third-party API to enumerate/download a user's iCloud photo library. The route is iCloud for Windows / Photos on Mac syncing to a local folder, which the local source already handles | Document the sync-folder route; no connector to build |

OAuth tokens live in the OS credential store (Keychain/Credential
Manager) on desktop, never in the index or repo. Each connector is an
optional extra (`pip install photo-top-picks[drive]`) so the core stays
dependency-light.

### Recommended sequence

- **Phase 0 — Engine API.** ✅ Job/progress events, review state,
  thumbnail service, reframe-as-data, source abstraction. CLI refactored
  onto it.
- **Phase 1 — Local web UI.** ✅ `top-picks serve`: source picker (local
  folder first, cloud shown as coming soon), progress, groups grid,
  group detail with override, reframe preview, export.
  Windows/Mac/Linux, no installer, no signing.
- **Phase 2 — Cloud sources.** Google Drive, then OneDrive, then Google
  Photos Picker; iCloud via sync folder (documented). Thumbnail-first
  throughout.
- **Phase 3 — Desktop installers.** Wrap the same UI (PyWebView for v1,
  Tauri if polish/updater justify it), Windows first, then Mac; signing +
  notarization + auto-update via GitHub Releases.
- **Phase 4 — Hosted review tier.** Thumbnail/contact-sheet sync, phone
  review, shareable close-call links. Hosted processing for small
  batches only if demand proves out.

Each phase is shippable on its own, and no phase throws away the previous
one's UI — that is the point of building the browser UI first.
