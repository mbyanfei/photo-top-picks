# Top Picks — automatic photo selection

Point it at a folder of photos. It groups near-identical shots (bursts,
same-pose retakes, same scene), picks the **best frame from every group**,
reframes poorly composed picks by cropping, and writes everything to an
output folder. **Your originals are only read — never modified, moved, or
deleted.**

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

Output folder:

| Folder/file | What's in it |
|---|---|
| `picks/` | a copy of the best shot from every group |
| `reframed/` | cropped copies of picks whose framing could improve |
| `contact_sheets/` | one labelled sheet per group — review a whole burst at a glance |
| `report.md` / `report.json` | every group, its pick, alternates, and why it won |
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
3. **Finalists** — perceptual hashes split a session that contains two
   scenes (consecutive frames more than 18/64 hash-bits apart start a
   new sub-group; `--phash-distance` tunes it — see "Grouping tuning" in
   ARCHITECTURE.md for the evidence behind 18); within each group,
   photos are ranked relative to each other (eyes open and sharpness
   weigh most — those are what ruin a frame).
4. **Pick** — the top-ranked frame wins; runners-up are listed as
   alternates. One **contact sheet per group** is the review surface: a
   human or a vision model checks sheets (one per group), not photos
   (hundreds of thousands). Only close calls need a full-size look.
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

Useful options: `--gap 30` (tighter time grouping), `--phash-distance 14`
(stricter scene splitting), `--workers 8` (more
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
```

## Roadmap

One numbering scheme everywhere (here, ARCHITECTURE.md, project board):
**iteration 1** CLI + local folder + local web UI (done) · **iteration
2** desktop wrapper for Windows/Mac around the same web UI · **iteration
3** cloud sources (Google Drive, OneDrive, Google Photos picker) ·
**iteration 4** publish to a server, hosted review first.

## Notes & limits

- JPEG/PNG/TIFF/WebP/HEIC input. RAW files (CR2/NEF/ARW) are ignored for
  triage by design — shoot RAW+JPEG and the JPEG drives selection; the
  winning RAW is the one with the same filename stem.
- Face/eye detection uses OpenCV Haar cascades (optional dependency).
  Without it, ranking uses sharpness/exposure/hash only.
- Scores are relative within a group. The contact sheet is the arbiter:
  if a pick looks wrong, the alternates are right there in the report.
  In the web UI, one click overrides a pick — overrides are remembered
  in the output folder's index and respected on re-runs.
- The web UI binds to `127.0.0.1` (this computer only) by default,
  because it serves your photo thumbnails. `--host` exists for people
  who know why they want it.
- Nothing is ever deleted. Culling the losers is a separate, deliberate
  step you take yourself, if ever.
- Contact sheets and reports contain thumbnails/filenames of your
  photos — treat the output folder as private as the originals before
  sharing it.
