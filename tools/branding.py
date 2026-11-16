"""Read and validate branding.env (shared by render.py and make-art.py)."""

from __future__ import annotations

import re
from pathlib import Path

LINE = re.compile(r'^([A-Z][A-Z0-9_]*)="([^"]*)"\s*(#.*)?$')

RULES = {
    "OS_NAME": (r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}", "letters, digits, spaces, . _ - (max 40)"),
    "OS_ID": (r"[a-z][a-z0-9-]{1,30}", "lowercase letters, digits and - (2-31 chars)"),
    "OS_VERSION": (r"[A-Za-z0-9][A-Za-z0-9._-]{0,19}", "letters, digits, . _ -"),
    "OS_CODENAME": (r"[A-Za-z0-9][A-Za-z0-9._-]{0,29}", "letters, digits, . _ -"),
    "OS_HOME_URL": (r"https?://[^\s\"'<>]+", "an http(s) URL"),
    "OS_SUPPORT_URL": (r"https?://[^\s\"'<>]+", "an http(s) URL"),
    "OS_BUG_URL": (r"https?://[^\s\"'<>]+", "an http(s) URL"),
    "LIVE_USER": (r"[a-z_][a-z0-9_-]{0,30}", "a valid Linux user name"),
    "LIVE_PASSWORD": (r"[A-Za-z0-9._@%+=:,/-]{1,64}", "no spaces, quotes, $ or backslashes"),
    "LIVE_HOSTNAME": (r"[a-z0-9][a-z0-9-]{0,62}", "a valid host name"),
    "COLOR_BG": (r"#[0-9a-fA-F]{6}", "#rrggbb"),
    "COLOR_SURFACE": (r"#[0-9a-fA-F]{6}", "#rrggbb"),
    "COLOR_TEXT": (r"#[0-9a-fA-F]{6}", "#rrggbb"),
    "COLOR_MUTED": (r"#[0-9a-fA-F]{6}", "#rrggbb"),
    "COLOR_ACCENT": (r"#[0-9a-fA-F]{6}", "#rrggbb"),
}


class BrandingError(ValueError):
    pass


def parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for number, raw in enumerate(path.read_text().splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = LINE.match(line)
        if not match:
            raise BrandingError(f"{path}:{number}: expected KEY=\"value\", got: {raw}")
        values[match.group(1)] = match.group(2)
    return values


def validate(values: dict[str, str]) -> None:
    problems = []
    for key, (pattern, hint) in RULES.items():
        if key not in values:
            problems.append(f"{key} is missing")
        elif not re.fullmatch(pattern, values[key]):
            problems.append(f"{key}={values[key]!r} is invalid ({hint})")
    if problems:
        raise BrandingError("branding.env: " + "; ".join(problems))


def load(path: Path) -> dict[str, str]:
    """Parse, validate and add derived values (COLOR_*_RAW = rrggbb)."""
    values = parse_env(path)
    validate(values)
    for key in list(values):
        if key.startswith("COLOR_"):
            values[f"{key}_RAW"] = values[key].lstrip("#").lower()
    values["ISO_VOLUME"] = f"{values['OS_NAME']} {values['OS_VERSION']}"[:32]
    return values


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


if __name__ == "__main__":
    import sys

    target = Path(sys.argv[1] if len(sys.argv) > 1 else "branding.env")
    try:
        load(target)
    except (BrandingError, OSError) as err:
        print(err, file=sys.stderr)
        sys.exit(1)
    print(f"{target}: ok")
