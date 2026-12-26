"""Command-line interface for DupeHunter."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core import find_duplicates, human_size, move_to_trash, plan_actions


def parse_size(text: str) -> int:
    """Parse sizes like 1024, 10K, 5M, 1G (binary units)."""
    t = text.strip().upper()
    mult = 1
    for suffix, m in (("KIB", 1024), ("MIB", 1024**2), ("GIB", 1024**3),
                      ("K", 1024), ("M", 1024**2), ("G", 1024**3), ("B", 1)):
        if t.endswith(suffix):
            mult = m
            t = t[: -len(suffix)]
            break
    return int(float(t) * mult)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="dupehunter",
        description="Find duplicate files by content (SHA-256). Report-only by default; "
                    "nothing is deleted unless you pass --trash or --delete.")
    p.add_argument("dirs", nargs="+", help="directory (or file) to scan, repeatable")
    p.add_argument("--json", action="store_true", help="output machine-readable JSON")
    p.add_argument("--min-size", default="0", metavar="SIZE",
                   help="ignore files smaller than SIZE (e.g. 1024, 10K, 5M). Default: 0")
    p.add_argument("--exclude", action="append", default=[], metavar="PATTERN",
                   help="exclude directory/file name or glob, e.g. --exclude .git --exclude '*.tmp' (repeatable)")
    p.add_argument("--follow-symlinks", action="store_true",
                   help="follow symbolic links (default: skip them)")
    p.add_argument("--keep", choices=["oldest", "newest", "shortest-path"], default="oldest",
                   help="which copy to keep when trashing/deleting (default: oldest)")
    action = p.add_mutually_exclusive_group()
    action.add_argument("--trash", metavar="DIR",
                        help="move extra copies into DIR (preserving relative paths, never overwriting)")
    action.add_argument("--delete", action="store_true",
                        help="permanently delete extra copies (explicit opt-in)")
    p.add_argument("--dry-run", action="store_true",
                   help="with --trash/--delete: print what would happen, change nothing")
    p.add_argument("--version", action="version", version=f"dupehunter {__version__}")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        min_size = parse_size(args.min_size)
    except ValueError:
        print(f"error: invalid --min-size value: {args.min_size!r}", file=sys.stderr)
        return 2

    missing = [d for d in args.dirs if not Path(d).exists()]
    if missing:
        for d in missing:
            print(f"error: path does not exist: {d}", file=sys.stderr)
        return 2

    groups = find_duplicates(args.dirs, min_size=min_size, exclude=args.exclude,
                             follow_symlinks=args.follow_symlinks)
    plan = plan_actions(groups, keep=args.keep)
    total_reclaimable = sum(g.reclaimable for g in groups)
    total_files = sum(len(g.files) for g in groups)

    acting = bool(args.trash or args.delete)
    actions = []  # dicts describing planned/performed operations

    if args.json:
        out = {
            "groups": [
                {
                    "sha256": g.digest,
                    "size": g.size,
                    "reclaimable": g.reclaimable,
                    "keep": str(keeper.path),
                    "files": [str(f.path) for f in g.files],
                }
                for g, keeper, _extras in plan
            ],
            "total_groups": len(groups),
            "total_duplicate_files": total_files,
            "total_reclaimable": total_reclaimable,
            "keep_policy": args.keep,
            "dry_run": bool(args.dry_run),
        }
        if acting:
            for _g, _keeper, extras in plan:
                for f in extras:
                    entry = {"path": str(f.path),
                             "action": "trash" if args.trash else "delete",
                             "dry_run": bool(args.dry_run)}
                    if args.trash and not args.dry_run:
                        entry["destination"] = str(move_to_trash(f.path, Path(args.trash), args.dirs))
                    elif not args.dry_run:
                        f.path.unlink()
                    actions.append(entry)
            out["actions"] = actions
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    # Human-readable report
    if not groups:
        print("No duplicate files found. / 未发现重复文件。")
        return 0
    print(f"Found {len(groups)} duplicate group(s), {total_files} file(s). "
          f"Reclaimable: {human_size(total_reclaimable)} ({total_reclaimable} bytes) "
          f"if one copy per group is kept.")
    for i, (g, keeper, extras) in enumerate(plan, 1):
        print(f"\n[{i}] sha256={g.digest}")
        print(f"    size each: {human_size(g.size)} ({g.size} bytes)  "
              f"copies: {len(g.files)}  reclaimable: {human_size(g.reclaimable)}")
        for f in g.files:
            mark = "KEEP " if f is keeper else "extra"
            print(f"    [{mark}] {f.path}")
    print(f"\nTotal reclaimable: {human_size(total_reclaimable)} ({total_reclaimable} bytes)")

    if not acting:
        print("\nReport only: nothing was moved or deleted. "
              "Use --trash DIR or --delete (add --dry-run to preview).")
        return 0

    verb = f"move to trash dir {args.trash}" if args.trash else "PERMANENTLY DELETE"
    extras_all = [f for _g, _k, extras in plan for f in extras]
    print(f"\n{'[dry-run] Would ' if args.dry_run else ''}{verb} {len(extras_all)} extra file(s) "
          f"(keep policy: {args.keep}):")
    for f in extras_all:
        print(f"    {f.path}")
    if args.dry_run:
        print("[dry-run] Nothing was changed.")
        return 0
    for f in extras_all:
        if args.trash:
            dest = move_to_trash(f.path, Path(args.trash), args.dirs)
            print(f"moved: {f.path} -> {dest}")
        else:
            f.path.unlink()
            print(f"deleted: {f.path}")
    print(f"Done. Freed up to {human_size(total_reclaimable)} "
          f"({'moved to trash' if args.trash else 'deleted'}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
