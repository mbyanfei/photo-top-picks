# Architecture — Top Picks (automatic photo selection)

## Executive summary

Top Picks turns a folder of photos into a folder of best shots. It never
asks anyone — human or AI — to look at every photo. A five-stage funnel
(group → measure → finalists → pick → reframe) applies cheap tests to
everything and expensive attention only to finalists. Originals are
read-only throughout; every output is a copy in a separate folder.

## Iterations (the one numbering scheme)

Settled Dec 2026 after review found this document and the project board
numbering the same work differently. **Iteration numbers are the owner's
product roadmap** and are used identically here, in the README, and on
the board:

| Iteration | What | Status |
|---|---|---|
| **1** | CLI + local folder, engine API, local web UI (`top-picks serve`) | ✅ built (v0.2.x) |
| **2** | Desktop wrapper for Windows/Mac around the same web UI | ✅ built (v0.4.0, PyWebView; unsigned bundles) |
| **3** | Cloud sources: Google Drive → OneDrive → Google Photos Picker | contract specified below; not built |
| **4** | Publish to a server (hosted review tier first) | decided in principle; not deployed |

Implementation order may differ from numbering — e.g. the iteration-3
connector contract is specified before the iteration-2 wrapper is built,
because it gates design decisions — but the numbers never change meaning.
Earlier drafts called cloud "Phase 2" and desktop "Phase 3"; that scheme
is retired.

## The funnel

```text
  ALL PHOTOS            e.g. 673 (pilot) ... 300,000 (library)
      │
  1 GROUP        timestamps only, no decoding; recursive scan of a
      │          parent folder, subfolder = provenance, output
      │          folder excluded. gap > 60s = new burst session
      ▼
  ~100s of burst groups
      │
  2 MEASURE      thumbnail metrics in parallel, SQLite-cached:
      │          sharpness, exposure, clipping, phash, faces/eyes
      ▼
  burst subgroups (phash splits poses/scenes within a session)
      │
  3 SCENES       neighbouring subgroups of the same scenery merge
      │          (loose phash + colour-palette gate, ≤30 min, one
      │          subfolder); ranked within scene
      │
  4 PICK         sublinear picks per scene (~2/10, 3/20, 4/25),
      │          quality + pose/framing variety; contact sheet
      │          per scene (review cost = scenes, not photos)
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
| `scoring.py` | Within-scene z-score ranking (eyes > sharpness > exposure > clipping); phash burst splitting; scene merging; sublinear pick count + variety selection |
| `contact_sheet.py` | One labelled sheet per scene, every pick outlined — the human/AI review surface |
| `reframe.py` | Subject box (faces, else gradient saliency), rule-of-thirds crop, copies only, refuses input folder as output |
| `pipeline.py` | Orchestrates the funnel, parallel workers, report generation |
| `cli.py` | `top-picks <input> --out <output>`, `top-picks serve`, advanced `group`/`run` |
| `engine.py` | Library API every shell calls: `Engine.run(source, options, on_progress, cancel)`, progress events, overrides, thumbnail service |
| `sources.py` | Source-connector contract + `PhotoRecord`; `LocalFolderSource` reference implementation |
| `server.py` / `webui.py` | Localhost HTTP API + single-page web UI (the screen the desktop wrapper and hosted tier reuse) |
| `desktop.py` | Iteration-2 wrapper: same server on a free 127.0.0.1 port, shown in a PyWebView native window; closing the window shuts the server down |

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

## Grouping tuning

Two thresholds decide what counts as "the same moment", and both are
options, not constants buried in code:

- **Time gap** (`--gap`, default 60s): consecutive shots further apart
  than this start a new session. Retakes happen seconds apart; walking
  to the next viewpoint takes a minute or more.
- **Perceptual-hash distance** (`--phash-distance`, default 18 of 64
  bits): within a session, consecutive frames whose phash Hamming
  distance exceeds this split into sub-groups — the photographer turned
  to a different scene within the same minute. Chaining is transitive,
  so a slow pan can drift far from its first frame while each step stays
  under the threshold.

Pilot evidence (30-photo subset of a real trip, Dec 2026): the subset's
5 time-sessions split into 24 sub-groups, which looked like
over-fragmentation until the distances were examined — true retakes
measured ≤13, scene changes and panning frames ≥22. The default 18 sits
in the empty band between them. Raising it to ~28 would have merged the
subset to 13 groups but by joining genuinely different scenes (unrelated
phashes average ~32 apart); the subset was biased toward walking/panning
shots where most frames really are different scenes. Conclusion at the time: keep 18 for burst splitting. The Florida pilot
(Dec 26, 2026) then showed the real problem was one level up: posed
shots against one mural/wall/tower legitimately split into a subgroup
per pose (G031.1–G031.16), and one pick per subgroup gave ~20 picks
from 25 frames of one scenery. v0.4.0 therefore keeps 18 for bursts and
adds a **scene level**: neighbouring subgroups merge when a looser
phash distance (`--scene-distance`, default 26) is backed by
colour-palette similarity (27-bin RGB histogram intersection — same
background, different pose), within `--scene-gap` minutes (default 30)
and one provenance subfolder. Picks per scene scale sublinearly
(`--picks-density`): balanced 1–8 photos → 1, 9–16 → 2, 17–24 → 3,
25–32 → 4, cap 6; selection penalises near-duplicates of a pick and
bonuses unrepresented subgroups, so picks spread across poses/framing.
Burst subgroups remain in the report/UI nested inside their scene, and
pre-0.4 subgroup overrides map onto the containing scene.

Ranking notes: scores are z-scored **within** each group, so in a
2-photo group every feature is ±1σ by construction — small-group scores
are ordinal ("this one, not that one"), not magnitudes. A group is a
**close call** when the top-2 score gap is under 0.5
(`CLOSE_CALL_MARGIN`); close calls are what human review should look at
first. Capture-time caveat: EXIF `DateTimeOriginal` is usually naive
(no timezone); grouping only needs relative gaps within one camera, so
this is harmless until photos from multiple cameras/timezones mix in one
folder, or mtime fallback (which *is* timezone-aware, and shifts when
files are copied) interleaves with EXIF times.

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

### Iteration 1 foundations: engine API — ✅ built (v0.2.0)

`pipeline.run()` was already library-shaped, but a UI needs more than a
blocking call that returns a report. Iteration 1 delivered, in `engine.py` /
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

### Iteration 1: local web UI — ✅ built (v0.2.0)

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
6. **Export** — writes picks/ + reframed/ + report to a local output
   folder; summary of what was written, originals untouched. Cloud
   sources are read-only in v1 (see connector contract), so the UI must
   not promise upload-back to the source.

### Desktop options, honestly

The uncomfortable fact first: **Python packaging dominates**. However the
shell is built, the engine ships as a PyInstaller bundle (Pillow + NumPy,
+ OpenCV if face detection is included) of roughly 80–200 MB. Shell
choices move the total by tens of MB, not orders of magnitude.

| Option | How it works | Effort | Size | Verdict |
|---|---|---|---|---|
| **Local web UI** (`top-picks serve`) | Engine serves the web UI on localhost; opens the default browser | Lowest — it *is* iteration 1 | 0 extra | Ship first; works on Windows/Mac/Linux today, no installer |
| **PyWebView** | Python app window using the OS webview (WebView2/WKWebView), engine in-process | Low; pure Python, no Rust/Node | PyInstaller bundle only | Pragmatic desktop v1; weaker auto-update/polish story |
| **Tauri** | Rust shell + system webview; engine as a PyInstaller **sidecar** process | Medium; Rust toolchain, sidecar lifecycle/IPC, but best-in-class updater and native menus | Shell ~10 MB + sidecar (size advantage mostly evaporates) | Best *product* shell once desktop matters |
| **Electron** | Chromium + Node shell, engine as sidecar | Medium; mature, huge ecosystem | +150 MB Chromium on top of sidecar | Only if the team is JS-first; no advantage here |
| **PySide6/Qt** | Native widgets, engine in-process | Medium-high; a second UI to build and maintain | PyInstaller + Qt (~100 MB+) | Rejected: duplicates the web UI instead of reusing it |

**Signing is the real desktop cost, not the shell.** Unsigned installers
trigger Windows SmartScreen and macOS Gatekeeper warnings that most users
will not click through. Doing it properly means: a Windows code-signing
certificate (OV ~hundreds of USD/year plus SmartScreen reputation that
builds over downloads; EV costs more and skips the reputation wait;
Microsoft Artifact Signing Basic, ~USD 9.99/month as of late 2026, is
the cheaper modern route), an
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

A **source connector** feeds the same engine: enumerate photo records,
fetch a thumbnail (≤1024px) for triage, fetch full-res only for
picks/reframes. The funnel already works this way internally — metadata
first, thumbnails for measurement, full-res only at the end — so a cloud
library never needs to be downloaded wholesale: triage moves thumbnails
(~100–300 KB each), and only the ~1-in-7 picks move at full size.
Connectors cache into the same SQLite index, keyed by the record's
account-namespaced id + fingerprint (below), so cloud re-runs are
incremental too — and two accounts on the same provider never collide
in the index.

### Connector contract (specified before iteration 3 builds against it)

Drive and OneDrive must not each invent these semantics; the second
connector reuses the first one's contract, including its
thumbnail/auth abstraction. A connector provides `kind`, `label`,
`account_id`, `scope` (a `SourceScope`), `list_records()`,
`local_path(record)`, `thumbnail(record, max_edge)`, and
`full_path(record)` (see `sources.py`), and guarantees:

- **PhotoRecord fields.** `id`, `account_id`, `scope_id`, `name`
  (display only), `taken_at` (ISO 8601, may be empty),
  `taken_at_source` (`exif`/`provider`/`mtime`), `size_bytes`,
  `width`, `height`, `mime_type`, `fingerprint` +
  `fingerprint_source` (change-detection signal, precedence below),
  `path` (local sources only).
- **Account namespace in every id.** One person routinely has several
  accounts on one provider (personal + work/school), and provider item
  ids are only unique within an account/tenant — the same `fileId` /
  `itemId` string can exist in two accounts and mean two different
  photos. So the account (and tenant, where the provider has one) is
  part of the namespace, not an afterthought: OneDrive =
  `onedrive:{accountId}:{driveId}:{itemId}`; Drive =
  `drive:{accountId}:{fileId}` (use `sources.namespaced_id()`, which
  percent-escapes each segment so separators can't be forged by an id
  containing `:`). `account_id` is the provider's stable account id
  (Drive user `permissionId`, Graph user id + tenant id), never an
  email address (emails change and leak into the index). The index
  key, override matching, and delta-token storage all inherit this
  namespace; connecting a second account must never alias the first
  account's cached metrics or overrides. Local folders are the one
  implicit account (`account_id = "local"`, id = path relative to the
  input folder, unchanged for compatibility).
- **ID stability.** Within that namespace, ids are stable across runs
  so the index and human overrides keep matching the same photo.
  Never a download URL (they expire) and never a bare filename (they
  collide). A moved/renamed cloud item keeps its id; a moved local
  file does not (accepted, documented).
- **Enumeration scope is explicit.** A connector is constructed for one
  `SourceScope` — `folder` (one folder subtree), `drive-root` (the
  whole drive), `album`, or `picker-session` — with a stable
  `scope_id` (`{kind}:{rootId}`) carried on every record.
  `list_records()` enumerates exactly that scope, never silently more:
  folder-scoped and whole-drive enumeration are different products
  (cost, consent surface, delta behaviour), so the scope is a
  constructor parameter the UI shows, not a connector default. Delta
  tokens are keyed by **account + drive + scope**
  (`sources.delta_token_key()`) — a token minted for a folder delta is
  meaningless for a root delta and vice versa. Changing scope is a
  new enumeration: records outside the new scope are excluded from
  groups, but their index entries and overrides are retained (not
  deleted) in case the scope widens again; the new scope starts with
  a full enumeration (no delta token carries over), then goes
  incremental under its own token. Widening scope never re-measures
  photos already cached under the same account-namespaced id.
- **Shared / remote items: excluded in v1, deliberately.** OneDrive
  `remoteItem` entries (items shared into the drive from someone
  else's), Drive shortcuts, and shared-drive items are **not**
  enumerated by v1 connectors. They are where id stability, ownership,
  and thumbnail/full-res permission semantics get murky (a shortcut's
  target can move or be unshared; a remoteItem's real `driveId`/
  `itemId` live elsewhere), and silently following them would widen
  the consent surface beyond "my photos". The connector skips them and
  counts them in its enumeration summary so the exclusion is visible,
  not silent. Supporting them later means resolving to the target's
  own account-namespaced id and deduplicating against items already
  enumerated directly — a designed feature, not a flag flip.
- **Capture-time precedence.** Provider photo facet / EXIF
  `DateTimeOriginal` first (OneDrive `photo.takenDateTime`, Drive
  `imageMediaMetadata.time`), then provider created/modified time, then
  local mtime. Record which source won in `taken_at_source`. Naive EXIF
  times have no timezone; grouping uses relative gaps, so this only
  bites when cameras/timezones mix (see Grouping tuning). Camera clocks
  can also simply be wrong: in one real library the metadata dates ran
  about a day behind the actual itinerary. Relative gaps — and therefore
  grouping — were unaffected, but absolute dates and any day-bucketing
  built on them would be off by that offset. Connectors must preserve
  the camera/provider-reported time and its source as-is rather than
  silently "correcting" it; surfacing the discrepancy (and any future
  user-confirmed clock-offset correction) belongs in the review layer,
  where the user can see which dates are camera-reported.
- **Thumbnail semantics.** `thumbnail(record, max_edge)` returns a PIL
  image with long edge ≤ `max_edge` (engine asks 1024), orientation
  applied. **Orientation normalisation is the connector's job,
  regardless of source:** provider thumbnails are inconsistent here
  (Graph's `originalOrientation` is personal-account-only; Drive
  thumbnail links may or may not bake rotation in), so the connector
  applies EXIF orientation itself and the engine always measures an
  upright image — metrics, phash, and face detection must never see a
  sideways frame because one provider pre-rotated and another didn't.
  Provider sizes differ — OneDrive offers 48/176/1920px, so request a
  custom ~1024 size or downscale the large one; 176px is too small for
  sharpness metrics. **Zero-thumbnail fallback is mandatory:** some
  items have no thumbnail at all; the connector then does a
  ranged/full download and downscales locally. Triage must never fail
  just because a provider skipped thumbnail generation. A useful
  side-effect: provider thumbnails are already-decoded JPEGs, so
  formats the local stack can't decode (HEIC without a plugin) can
  still be triaged cloud-side via Graph/Drive thumbnails; only
  full-res reframe of a HEIC pick needs local HEIC decode.
- **Full-res semantics.** `full_path(record)` materialises the original
  bytes to a local cache file and returns its path; called only for
  picks/reframes. Short-lived download URLs (OneDrive `/content` 302,
  `@microsoft.graph.downloadUrl`; Drive `alt=media`) are fetched
  immediately and never persisted.
- **Pagination, retry, rate limits.** Enumeration follows provider
  pagination internally (`@odata.nextLink`, Drive `nextPageToken`) and
  yields a complete list or raises — never a silent partial library.
  429/503 responses honour `Retry-After` with exponential backoff and
  jitter; concurrency is capped (thumbnail fetch is the hot path; batch
  endpoints where offered, e.g. Graph `$batch`, `$expand=thumbnails` to
  avoid N+1).
- **Change detection / delta.** Re-runs must be incremental. Where the
  provider offers a delta feed, persist its opaque token in the index
  keyed by account + drive + scope (above) (OneDrive
  `@odata.deltaLink` from a delta query over the connector's scope,
  handling `@removed` deletions and 410 Gone = full resync of that
  scope; Drive Changes API page token). Otherwise compare
  `fingerprint` + `size_bytes` per record and re-measure only what
  changed. **Fingerprint precedence is fixed**
  (`sources.change_fingerprint()`): provider **content hash** first
  (Drive `md5Checksum`, OneDrive `quickXorHash`), then **cTag** (Graph
  content tag, changes only when content changes), then a
  size+modified-time composite. **Never eTag alone** — Graph eTags
  change on metadata edits (rename, facet updates) with identical
  bytes, which would invalidate the cache and re-measure unchanged
  photos. Content hashes can be absent (Drive omits `md5Checksum` for
  some items, e.g. certain uploads/shared items), so absence falls
  through to the next signal rather than failing or treating the photo
  as perpetually changed; `fingerprint_source` records which signal
  won so a later run that gains a hash doesn't spuriously invalidate.
  Deleted source items are dropped from groups; their overrides are
  kept in the index in case the item returns.
- **Auth, least privilege — read-only v1, explicitly.** Read-only
  scopes only: OneDrive delegated `Files.Read` (+ `offline_access` for
  refresh; MSAL public-client PKCE, `common` authority, work/school
  accounts may need admin consent); Drive `drive.readonly` (or
  `drive.file` if a picker-based flow ever suffices). Tokens live in
  the OS credential store, keyed by account id, never in the index or
  repo. Each connector is an optional extra
  (`pip install photo-top-picks[drive]`) so the core stays
  dependency-light. **Connectors never write to the source in v1** —
  no upload-back, no album creation, no metadata edits — and the UI
  must not promise otherwise. Write-back, if it ever ships, is a
  separately-scoped feature requiring a scope upgrade
  (`Files.ReadWrite` / `drive.file` write) and fresh user consent at
  that moment; it is never silently bundled into the read consent.

| Source | Route | Limits, accurately | Sequence |
|---|---|---|---|
| **Local folder** | Filesystem (today); also covers synced folders | None | ✅ Done — first |
| **Google Drive** | Drive API + OAuth; list/search, thumbnail links, ranged download | Full access to the user's Drive with consent; OAuth app verification needed for public launch (sensitive scopes) | Next — best API of the cloud set |
| **OneDrive** | Microsoft Graph + OAuth; drive items, thumbnails endpoint | Full access with consent; personal vs work/school accounts differ | After Drive — same shape, second implementation |
| **Google Photos** | **Picker API** for existing photos; Library API for app-created albums (export target) | Since **Mar 31, 2025** the Library API only sees albums/media **created by the app itself** — whole-library browsing/search and shared albums were removed. Existing photos are reachable only through the Picker: the user interactively selects items (up to ~2,000 per session, download URLs short-lived), so "point it at my whole library/album and walk away" is not possible via API. Fallbacks: user downloads an album (zip) or Google Takeout export, then it's a local folder | Picker flow after Drive/OneDrive; album-zip/Takeout works today via local folder |
| **iCloud** | No public API for iCloud Photos | Apple offers no third-party API to enumerate/download a user's iCloud photo library. The route is iCloud for Windows / Photos on Mac syncing to a local folder, which the local source already handles | Document the sync-folder route; no connector to build |

### Recommended sequence (= iteration numbering above)

- **Iteration 1 — CLI, engine API, local web UI.** ✅ Job/progress
  events, review state, thumbnail service, reframe-as-data, source
  abstraction; `top-picks serve` with groups grid, override, reframe
  preview, export. Windows/Mac/Linux, no installer, no signing.
- **Iteration 2 — Desktop wrapper.** ✅ Built v0.3.0, Windows bundle fixed v0.3.2: `top-picks desktop`
  (`desktop.py`, PyWebView optional extra) serves the same UI on a free
  127.0.0.1 port in a native window; `packaging/top-picks.spec` +
  `.github/workflows/desktop-build.yml` produce versioned Windows/macOS
  bundles. Bundles are unsigned (SmartScreen/Gatekeeper click-through
  documented in README); signing + notarization + auto-update remain a
  deliberate later step, as does Tauri if polish/updater justify it.
  OpenCV face detection is not bundled (size); the pip route keeps it.
- **Iteration 3 — Cloud sources.** Google Drive, then OneDrive (reusing
  the Drive contract/abstraction), then Google Photos Picker; iCloud via
  sync folder (documented). Thumbnail-first throughout, per the
  connector contract above.
- **Iteration 4 — Publish to a server.** Hosted review tier first
  (thumbnail/contact-sheet sync, phone review, shareable close-call
  links, behind auth). Hosted processing for small batches only if
  demand proves out.

Implementation order may interleave (connector contract and design
before the wrapper build; pilot feedback informing wrapper-vs-cloud
priority) without renumbering anything.

Each iteration is shippable on its own, and none throws away the
previous one's UI — that is the point of building the browser UI first.
