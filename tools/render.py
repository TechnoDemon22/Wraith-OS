#!/usr/bin/env python3
"""Replace {{KEY}} tokens in a directory tree with values from branding.env.

usage: render.py --env branding.env [--set KEY=VALUE ...] [--check] DIR

Text files are rewritten in place (keep a copy: build.sh renders a fresh
copy of variant/ for every build). Binary files and symlinks are skipped.
Any token without a value is an error, so typos can't reach the image.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from branding import BrandingError, load  # noqa: E402

TOKEN = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pf2", ".edj", ".gz", ".xz"}


def is_text(path: Path) -> bool:
    if path.suffix.lower() in BINARY_SUFFIXES:
        return False
    try:
        chunk = path.read_bytes()[:4096]
    except OSError:
        return False
    return b"\0" not in chunk


def render_text(text: str, values: dict[str, str]) -> tuple[str, set[str]]:
    missing: set[str] = set()

    def replace(match: re.Match) -> str:
        key = match.group(1)
        if key in values:
            return values[key]
        missing.add(key)
        return match.group(0)

    return TOKEN.sub(replace, text), missing


def render_tree(root: Path, values: dict[str, str], check_only: bool = False) -> list[str]:
    """Render every text file under root. Returns 'file: TOKEN' problems."""
    problems: list[str] = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file() or not is_text(path):
            continue
        text = path.read_text(encoding="utf-8")
        rendered, missing = render_text(text, values)
        problems.extend(f"{path.relative_to(root)}: {{{{{key}}}}}" for key in sorted(missing))
        if not check_only and rendered != text:
            mode = path.stat().st_mode
            path.write_text(rendered, encoding="utf-8")
            path.chmod(mode)
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--env", required=True, type=Path)
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--check", action="store_true", help="only report unknown tokens")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args(argv)

    try:
        values = load(args.env)
    except (BrandingError, OSError) as err:
        print(f"render: {err}", file=sys.stderr)
        return 1
    for item in args.set:
        key, sep, value = item.partition("=")
        if not sep:
            print(f"render: --set needs KEY=VALUE, got {item}", file=sys.stderr)
            return 2
        values[key] = value

    problems = render_tree(args.directory, values, args.check)
    if problems:
        print("render: unknown tokens:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
