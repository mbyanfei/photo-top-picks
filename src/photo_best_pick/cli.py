"""Command-line interface.

Main use — point it at a folder of photos, get the best shots out:

  top-picks <input-folder> --out <output-folder>

The input folder is only read, never modified. The output folder gets:
  picks/           a copy of the best shot from every group
  reframed/        cropped copies of picks whose framing could improve
  contact_sheets/  one labelled sheet per group for quick review
  report.md/json   every group, its pick, alternates, and why
  index.sqlite     resumable metrics cache (re-runs skip finished photos)

Web UI (same engine, in your browser):
  top-picks serve [--input DIR] [--out DIR] [--port 8765]

Desktop window (same web UI, in its own app window; needs the
optional PyWebView extra: pip install -e ".[desktop]"):
  top-picks desktop [--input DIR] [--out DIR]

Advanced:
  top-picks group --input DIR [--gap 60] [--out groups.json]
  top-picks run   --input DIR [--groups groups.json] [--out DIR] ...
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .grouping import group_by_time, scan_folder
from .pipeline import run


def _add_run_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--gap", type=float, default=60.0,
                        help="seconds between shots that starts a new group")
    parser.add_argument("--phash-distance", type=int, default=18,
                        help="max phash Hamming distance (of 64) for "
                             "consecutive frames to count as same burst")
    parser.add_argument("--scene-distance", type=int, default=26,
                        help="looser phash distance for merging burst "
                             "groups into one scene (palette-gated); "
                             "higher merges more aggressively")
    parser.add_argument("--scene-gap", type=float, default=30.0,
                        help="minutes between burst groups that can "
                             "still be one scene (default 30)")
    parser.add_argument("--picks-density",
                        choices=["fewer", "balanced", "more"],
                        default="balanced",
                        help="picks per scene: balanced gives ~2 per "
                             "10 photos, ~3 per 20, ~4 per 25")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-edge", type=int, default=1024,
                        help="thumbnail size for triage metrics")
    parser.add_argument("--no-faces", action="store_true",
                        help="skip face/eye (blink) detection")
    parser.add_argument("--no-sheets", action="store_true")
    parser.add_argument("--no-reframe", action="store_true")


def _progress(event) -> None:
    if event.stage == "measure" and event.total:
        print(f"\r{event.message}: {event.done}/{event.total}"
              f" ({event.cached} from cache)", end="", flush=True)
    elif event.message:
        print(event.message)


def _run_and_report(args, input_dir, groups_file, output_dir) -> int:
    report = run(input_dir=input_dir, groups_file=groups_file,
                 on_progress=_progress,
                 output_dir=output_dir, gap_seconds=args.gap,
                 workers=args.workers, max_edge=args.max_edge,
                 detect_faces=not args.no_faces,
                 make_sheets=not args.no_sheets,
                 reframe_picks=not args.no_reframe,
                 phash_max_distance=args.phash_distance,
                 scene_phash_distance=args.scene_distance,
                 scene_gap_seconds=args.scene_gap * 60,
                 picks_density=args.picks_density)
    print(f"{report['photo_count']} photos in, "
          f"{report['subgroup_count']} burst groups -> "
          f"{report['scene_count']} scenes, "
          f"{len(report['picks'])} best shots picked")
    if report["missing_count"]:
        print(f"warning: {report['missing_count']} grouped photos not found "
              f"in the input folder (e.g. {report['missing_sample'][:3]})",
              file=sys.stderr)
    out = Path(output_dir)
    print(f"best shots:     {out / 'picks'}")
    print(f"reframed:       {out / 'reframed'}")
    print(f"contact sheets: {out / 'contact_sheets'}")
    print(f"report:         {out / 'report.md'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # Web UI shell
    if argv and argv[0] == "serve":
        parser = argparse.ArgumentParser(prog="top-picks serve")
        parser.add_argument("--input", default="",
                            help="photo folder to pre-fill in the UI")
        parser.add_argument("--out", "--output", dest="out", default="",
                            help="output folder to pre-fill in the UI")
        parser.add_argument("--port", type=int, default=8765)
        parser.add_argument("--host", default="127.0.0.1",
                            help="bind address (default: this computer only)")
        parser.add_argument("--no-browser", action="store_true",
                            help="don't open the browser automatically")
        args = parser.parse_args(argv[1:])
        from .server import serve
        serve(input_dir=args.input, output_dir=args.out, host=args.host,
              port=args.port, open_browser=not args.no_browser)
        return 0

    # Desktop window shell (iteration 2)
    if argv and argv[0] == "desktop":
        parser = argparse.ArgumentParser(prog="top-picks desktop")
        parser.add_argument("--input", default="",
                            help="photo folder to pre-fill in the UI")
        parser.add_argument("--out", "--output", dest="out", default="",
                            help="output folder to pre-fill in the UI")
        parser.add_argument("--width", type=int, default=1280)
        parser.add_argument("--height", type=int, default=860)
        args = parser.parse_args(argv[1:])
        from .desktop import DesktopUnavailable, run_desktop
        try:
            return run_desktop(input_dir=args.input, output_dir=args.out,
                               width=args.width, height=args.height)
        except DesktopUnavailable as exc:
            print(str(exc), file=sys.stderr)
            return 2

    # Advanced subcommands
    if argv and argv[0] in ("group", "run"):
        parser = argparse.ArgumentParser(prog="top-picks")
        sub = parser.add_subparsers(dest="command", required=True)
        g = sub.add_parser("group", help="group photos by capture-time gaps")
        g.add_argument("--input", required=True)
        g.add_argument("--gap", type=float, default=60.0)
        g.add_argument("--out", default="groups.json")
        r = sub.add_parser("run", help="full pipeline with a groups file")
        r.add_argument("--input")
        r.add_argument("--groups")
        r.add_argument("--out", "--output", dest="out",
                       default="top-picks-output")
        _add_run_options(r)
        args = parser.parse_args(argv)
        if args.command == "group":
            groups = group_by_time(scan_folder(args.input), args.gap)
            Path(args.out).write_text(json.dumps(
                {"gap_seconds": args.gap, "group_count": len(groups),
                 "groups": groups}, indent=1))
            print(f"{sum(g['count'] for g in groups)} photos -> "
                  f"{len(groups)} groups, written to {args.out}")
            return 0
        return _run_and_report(args, args.input, args.groups, args.out)

    # Main interface: top-picks <input-folder> --out <output-folder>
    parser = argparse.ArgumentParser(
        prog="top-picks",
        description="Automatic photo selection: point it at a folder of "
                    "photos, get the best shot from every burst/scene. "
                    "Input folder is read-only; originals never change.")
    parser.add_argument("input", help="photo folder, or a parent folder of subfolders "
                     "(searched recursively; output folder excluded)")
    parser.add_argument("--out", "--output", dest="out",
                        default="top-picks-output",
                        help="output folder (default: top-picks-output)")
    parser.add_argument("--groups",
                        help="optional precomputed groups JSON")
    _add_run_options(parser)
    args = parser.parse_args(argv)
    if not Path(args.input).is_dir():
        parser.error(f"input folder not found: {args.input}")
    if Path(args.out).resolve() == Path(args.input).resolve():
        parser.error("--out must be a different folder from the input "
                     "(originals are never touched)")
    return _run_and_report(args, args.input, args.groups, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
