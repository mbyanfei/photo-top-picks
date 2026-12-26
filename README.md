# Top Picks — automatic photo selection

Point it at a folder of photos — or at a **parent folder** whose
subfolders hold the photos (e.g. one subfolder per day); subfolders are
found automatically, and an output folder inside the parent (e.g.
`top-picks`) is never scanned back in. It groups shots into bursts,
merges bursts of the **same scenery** into scenes, picks a small set of
**best frames per scene** (about 2 per 10 photos, 3 per 20, 4 per 25 —
not one per pose), reframes poorly composed picks by cropping, and
writes everything to an output folder. **Your originals are only read —
never modified, moved, or deleted.**

```text
top-picks <input-folder> --out <output-folder>
```

Prefer clicking to typing? Same engine, in your browser:

```text
top-picks serve
```

That opens the Top Picks web UI on your own computer (nothing leaves the
machine): pick a source folder, watch it scan, review each group's
finalists with scores and reasons, override any winner with one click,
preview the reframe crop, then export. Cloud sources (Google Drive,
OneDrive, Google Photos) are shown in the picker as coming soon.

Prefer an app window to a browser tab? Same screens, own window
(iteration 2, needs the optional PyWebView extra):

```text
pip install -e ".[desktop]"
top-picks desktop
```

Closing the window stops everything. Pre-fill folders the same way:
`top-picks desktop --input "…" --out "…"`.

### Desktop app downloads (unsigned, for now)

The GitHub Actions workflow **Desktop build (unsigned)** produces
`TopPicks-<version>-windows-x64` and `TopPicks-<version>-macos-arm64`
bundles (Actions tab → run it, or push a `v*` tag). They are **not
code-signed yet**, so the first launch warns — that is the OS being
careful about unsigned downloads, not a detection:

- **Windows:** SmartScreen says "Windows protected your PC" → click
  **More info** → **Run anyway**.
- **macOS:** Gatekeeper refuses the first open → right-click (Control-
  click) the app → **Open** → **Open** again. If that is not offered:
  System Settings → Privacy & Security → **Open Anyway**.

If a Windows bundle ever stops at startup with "Failed to resolve
Python.Runtime.Loader.Initialize", Windows has marked the extracted
files as downloaded from the internet and .NET refuses to load them
(the v0.3.0 bug). Bundles from v0.3.2 on handle this themselves; for
an older bundle, right-click the downloaded zip → Properties → tick
**Unblock** → OK, then extract it again.

Signing (Windows certificate / Apple Developer notarization) is a
deliberate later step with recurring costs; until then these warnings
are documented rather than hidden. The bundled app ranks without face/
blink detection (OpenCV is not bundled, to keep the download smaller);
the `pip install -e ".[faces]"` + `top-picks serve` route has it.

Output folder:

| Folder/file | What's in it |
|---|---|
| `picks/` | copies of the scene picks, mirroring your subfolders (`picks/2026-12-20/…`) |
| `reframed/` | cropped copies of picks whose framing could improve (same subfolder layout) |
| `contact_sheets/` | one labelled sheet per scene, every pick outlined |
| `report.md` / `report.json` | every scene, its burst groups, picks, alternates, and why |
| `index.sqlite` | resumable cache — re-runs skip photos already measured |

## How it works (the funnel)

Nobody reviews hundreds of thousands of photos one by one — and neither
does this tool. Each stage is cheaper than the next and shrinks the pile:

1. **Group** — sort by capture time, split where the gap between shots
   exceeds 60 seconds. Same-pose retakes happen seconds apart; walking to
   the next viewpoint takes a minute+. No image decoding at all.
2. **Measure** — every photo is measured on a **thumbnail** (max 1024px,
   decoded at reduced size, never full RAW): sharpness (Laplacian
   variance), exposure and clipping, contrast, colour, a perceptual hash,
   and face/eye detection for blink detection. Measurements are cached in
   SQLite keyed by a file fingerprint, computed by parallel workers, and
   resumable — interrupt a 300,000-photo run and it picks up where it left
   off; re-runs only process new photos.
3. **Finalists** — perceptual hashes split a session into burst
   sub-groups (consecutive frames more than 18/64 hash-bits apart;
   `--phash-distance` tunes it), then neighbouring sub-groups showing
   the **same scenery** merge into a **scene**: a looser hash distance
   (`--scene-distance`, default 26) gated by colour-palette similarity,
   within 30 minutes and one subfolder. Posed shots against one mural,
   wall, or tower are one scene however many poses — the Florida pilot
   showed one pick per pose subgroup turning 25 frames into ~20 picks.
4. **Pick** — each scene earns a sublinear number of picks
   (`--picks-density fewer|balanced|more`; balanced ≈ 2 per 10 photos,
   3 per 20, 4 per 25, cap 6), chosen for quality *and* variety:
   eyes-open/sharp frames first, near-duplicates of a pick penalised,
   different poses/framing preferred. One **contact sheet per scene**
   is the review surface; burst groups stay visible inside the scene
   in the UI/report, and a one-click override makes any frame the
   scene's first pick.
5. **Reframe** — picks with dead space or an off-centre subject get a
   cropped copy (rule-of-thirds placement, same aspect ratio). This is the
   only stage that decodes full resolution, and only for the picks.

So cost grows with thumbnails at the wide end, with groups in the middle,
and with picks at the narrow end. A 673-photo trip and a 300,000-photo
library run the same code.

See [ARCHITECTURE.md](ARCHITECTURE.md) for components, data flow, and the
scaling design in detail.

## Run it yourself (Windows)

You need Python 3.10 or newer. One-time setup:

1. Install Python from <https://www.python.org/downloads/> — tick
   **"Add python.exe to PATH"** in the installer.
2. Download/clone this project, then open **PowerShell** in its folder
   (Shift + right-click in the folder → "Open PowerShell window here",
   or `cd` to it).
3. Create a virtual environment and install:

   ```powershell
   py -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -e .
   pip install -e ".[faces]"   # optional: blink detection (OpenCV)
   ```

   If PowerShell blocks the activate script, run
   `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or just use
   `.venv\Scripts\python.exe` in place of `python` below.

4. Run it — either the web UI:

   ```powershell
   top-picks serve
   ```

   Your browser opens the Top Picks page. Type (or paste) your photo
   folder and an output folder, click **Find my top picks**, then review
   the groups and click **Export picks**. Press `Ctrl+C` in PowerShell
   when you're done. To pre-fill the folders:
   `top-picks serve --input "C:\Users\you\Pictures\Trip Photos" --out "C:\Users\you\Pictures\Trip Top Picks"`

   …or the command line, on a folder of photos:

   ```powershell
   top-picks "C:\Users\you\Pictures\Trip Photos" --out "C:\Users\you\Pictures\Trip Top Picks"
   ```

   (Quotes matter when the path has spaces.) When it finishes, open the
   output folder: `picks\` has your best shots, `contact_sheets\` lets you
   sanity-check each group, `report.md` explains every pick.

Useful options: `--picks-density fewer` (even fewer picks per scene),
`--scene-distance 30` (merge scenery more aggressively) or `22`
(cautious), `--gap 30` (tighter time grouping), `--workers 8` (more
parallelism), `--no-faces`, `--no-reframe`, `--max-edge 768` (faster
triage). `top-picks --help` lists them all.

On macOS/Linux the same steps work with `python3 -m venv .venv` and
`source .venv/bin/activate`.

## Try it without real photos

```bash
python examples/make_synthetic.py          # writes synthetic-photos/
top-picks synthetic-photos --out synthetic-output
top-picks serve --input synthetic-photos --out synthetic-output
python tests/test_pipeline.py              # smoke tests
python tests/test_engine.py                # engine API tests
python tests/test_server.py                # web UI tests (headless)
python tests/test_desktop.py               # desktop wrapper tests (mocked)
python tests/test_scenes.py                # scene merging + parent folders
```

## Roadmap

One numbering scheme everywhere (here, ARCHITECTURE.md, project board):
**iteration 1** CLI + local folder + local web UI (done) · **iteration
2** desktop wrapper for Windows/Mac around the same web UI (built
v0.4.0, unsigned bundles) · **iteration
3** cloud sources (Google Drive, OneDrive, Google Photos picker) ·
**iteration 4** publish to a server, hosted review first.

## Notes & limits

- JPEG/PNG/TIFF/WebP/HEIC input. RAW files (CR2/NEF/ARW) are ignored for
  triage by design — shoot RAW+JPEG and the JPEG drives selection; the
  winning RAW is the one with the same filename stem.
- Face/eye detection uses OpenCV Haar cascades (optional dependency).
  Without it, ranking uses sharpness/exposure/hash only.
- Scores are relative within a scene. The contact sheet is the arbiter:
  if a pick looks wrong, the alternates are right there in the report.
  In the web UI, one click makes any frame a scene's first pick —
  overrides are remembered in the output folder's index and respected
  on re-runs (pre-0.4 subgroup overrides are honoured too).
- The web UI binds to `127.0.0.1` (this computer only) by default,
  because it serves your photo thumbnails. `--host` exists for people
  who know why they want it.
- Nothing is ever deleted. Culling the losers is a separate, deliberate
  step you take yourself, if ever.
- Contact sheets and reports contain thumbnails/filenames of your
  photos — treat the output folder as private as the originals before
  sharing it.
