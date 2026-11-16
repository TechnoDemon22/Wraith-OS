"""Shared helpers for the {{OS_NAME}} desktop tools.

Everything here reads plain files from /proc and /sys (cgroup v2), so the
tools stay fast and need no extra Python packages. Paths can be redirected
for tests by passing a different root.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator, Optional

CGROUP_ROOT = Path("/sys/fs/cgroup")

# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def human_size(num_bytes: Optional[int]) -> str:
    """Format a byte count like `free -h`: 820K, 512M, 1.9G."""
    if num_bytes is None:
        return "?"
    value = float(num_bytes)
    for unit in ("B", "K", "M", "G", "T"):
        if value < 1024 or unit == "T":
            if unit in ("B", "K", "M"):
                return f"{value:.0f}{unit}"
            return f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}T"  # pragma: no cover - loop always returns


def read_int(path: Path) -> Optional[int]:
    """Read an integer from a sysfs/cgroupfs file. "max" and errors give None."""
    try:
        text = path.read_text().strip()
    except OSError:
        return None
    if not text or text == "max":
        return None
    try:
        return int(text.split()[0])
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# /proc/meminfo and zram
# ---------------------------------------------------------------------------


def meminfo(path: Path = Path("/proc/meminfo")) -> dict[str, int]:
    """Return /proc/meminfo values in bytes (keys as in the file)."""
    values: dict[str, int] = {}
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return values
    for line in lines:
        key, _, rest = line.partition(":")
        parts = rest.split()
        if not parts:
            continue
        try:
            number = int(parts[0])
        except ValueError:
            continue
        if len(parts) > 1 and parts[1] == "kB":
            number *= 1024
        values[key.strip()] = number
    return values


@dataclass
class ZramStats:
    devices: int = 0
    disksize: int = 0      # configured size of all zram devices
    orig_data: int = 0     # uncompressed bytes currently stored
    compr_data: int = 0    # compressed size of that data
    mem_used: int = 0      # RAM actually used, including allocator overhead

    @property
    def ratio(self) -> float:
        if self.compr_data <= 0:
            return 0.0
        return self.orig_data / self.compr_data


def zram_stats(sys_block: Path = Path("/sys/block")) -> ZramStats:
    """Sum mm_stat over all zram devices (see the kernel's zram docs)."""
    stats = ZramStats()
    try:
        devices = sorted(p for p in sys_block.iterdir() if p.name.startswith("zram"))
    except OSError:
        return stats
    for dev in devices:
        disksize = read_int(dev / "disksize") or 0
        if disksize == 0:
            continue
        stats.devices += 1
        stats.disksize += disksize
        try:
            fields = (dev / "mm_stat").read_text().split()
        except OSError:
            continue
        # orig_data_size compr_data_size mem_used_total mem_limit ...
        if len(fields) >= 3:
            stats.orig_data += int(fields[0])
            stats.compr_data += int(fields[1])
            stats.mem_used += int(fields[2])
    return stats


# ---------------------------------------------------------------------------
# systemd unit names
# ---------------------------------------------------------------------------

_HEX_ESCAPE = re.compile(r"\\x([0-9a-fA-F]{2})")


def systemd_unescape(text: str) -> str:
    """Undo systemd-escape for a unit-name fragment (\\x2d -> -).

    Escapes are bytes, so multi-byte UTF-8 characters are rebuilt."""
    out = bytearray()
    position = 0
    for match in _HEX_ESCAPE.finditer(text):
        out += text[position:match.start()].encode("utf-8")
        out.append(int(match.group(1), 16))
        position = match.end()
    out += text[position:].encode("utf-8")
    return out.decode("utf-8", errors="replace")


def systemd_escape(text: str) -> str:
    """Escape a string for use inside a unit name, like systemd-escape.

    Keeps [A-Za-z0-9:_.] (a leading dot is escaped), turns everything else,
    including '-', into \\xNN. '/' becomes '-' as in systemd-escape.
    """
    out = []
    for index, char in enumerate(text):
        if char == "/":
            out.append("-")
        elif char.isascii() and (char.isalnum() or char in ":_.") and not (
            index == 0 and char == "."
        ):
            out.append(char)
        else:
            out.extend(f"\\x{byte:02x}" for byte in char.encode("utf-8"))
    return "".join(out) or "app"


_WRAITH_UNIT = re.compile(r"^app-wraith-(?P<name>.+)-(?P<rand>[0-9]+)\.(?:scope|service)$")
_GENERIC_APP = re.compile(
    r"^app-(?:(?P<launcher>[^-]+)-)?(?P<name>.+?)(?:@[^.]*)?(?:-[0-9a-f]{6,}|-[0-9]+)?\.(scope|service)$"
)


def unit_label(unit: str) -> str:
    """Human label for a cgroup/unit name.

    app-wraith-firefox\\x2desr-12345.service -> firefox-esr
    app-gnome-org.gnome.Foo-4242.scope     -> org.gnome.Foo
    foot-server.service                    -> foot-server
    """
    match = _WRAITH_UNIT.match(unit)
    if match:
        return systemd_unescape(match.group("name"))
    if unit.startswith("app-"):
        generic = _GENERIC_APP.match(unit)
        if generic:
            return systemd_unescape(generic.group("name"))
    for suffix in (".service", ".scope", ".slice"):
        if unit.endswith(suffix):
            return systemd_unescape(unit[: -len(suffix)])
    return systemd_unescape(unit)


# ---------------------------------------------------------------------------
# cgroup v2 walking
# ---------------------------------------------------------------------------


@dataclass
class Group:
    """One cgroup that represents an app, a service or the desktop session."""

    unit: str
    label: str
    kind: str              # "app", "background", "service", "session"
    path: Path
    memory: int = 0
    swap: int = 0
    frozen: bool = False
    procs: int = 0
    children: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return self.memory + self.swap


def cgroup_frozen(path: Path) -> bool:
    try:
        for line in (path / "cgroup.events").read_text().splitlines():
            key, _, value = line.partition(" ")
            if key == "frozen":
                return value.strip() == "1"
    except OSError:
        pass
    return False


def count_procs(path: Path) -> int:
    total = 0
    try:
        total += len([l for l in (path / "cgroup.procs").read_text().split() if l])
    except OSError:
        pass
    try:
        for child in path.iterdir():
            if child.is_dir():
                total += count_procs(child)
    except OSError:
        pass
    return total


def _make_group(path: Path, kind: str) -> Group:
    group = Group(unit=path.name, label=unit_label(path.name), kind=kind, path=path)
    group.memory = read_int(path / "memory.current") or 0
    group.swap = read_int(path / "memory.swap.current") or 0
    group.frozen = cgroup_frozen(path)
    group.procs = count_procs(path)
    return group


def user_slice(uid: int, root: Path = CGROUP_ROOT) -> Path:
    return root / "user.slice" / f"user-{uid}.slice"


def user_manager(uid: int, root: Path = CGROUP_ROOT) -> Path:
    return user_slice(uid, root) / f"user@{uid}.service"


SLICE_KIND = {"app.slice": "app", "background.slice": "background"}


def _iter_units(slice_path: Path) -> Iterator[Path]:
    """Yield unit cgroups (scopes/services) below a slice, descending into
    nested slices such as app-gnome.slice."""
    try:
        entries = sorted(slice_path.iterdir())
    except OSError:
        return
    for entry in entries:
        if not entry.is_dir():
            continue
        if entry.name.endswith(".slice"):
            yield from _iter_units(entry)
        elif entry.name.endswith((".scope", ".service")):
            yield entry


def collect_groups(uid: Optional[int] = None, root: Path = CGROUP_ROOT) -> list[Group]:
    """All memory-holding groups of one user, biggest first."""
    if uid is None:
        uid = os.getuid()
    groups: list[Group] = []

    # Login session(s): the compositor, panel, terminals and everything
    # started from a terminal without wraith-run.
    try:
        for entry in sorted(user_slice(uid, root).glob("session-*.scope")):
            group = _make_group(entry, "session")
            group.label = "desktop session (incl. terminal tools)"
            groups.append(group)
    except OSError:
        pass

    manager = user_manager(uid, root)
    try:
        slices = sorted(p for p in manager.iterdir() if p.is_dir())
    except OSError:
        slices = []
    for slice_path in slices:
        if not slice_path.name.endswith(".slice"):
            continue
        kind = SLICE_KIND.get(slice_path.name, "service")
        for unit in _iter_units(slice_path):
            groups.append(_make_group(unit, kind))

    groups.sort(key=lambda g: g.total, reverse=True)
    return groups


def app_groups(groups: Iterable[Group]) -> list[Group]:
    """Groups the user may hibernate: apps started in app/background slices."""
    return [g for g in groups if g.kind in ("app", "background")]


def find_group(groups: Iterable[Group], query: str) -> Optional[Group]:
    """Find by exact unit name first, then by label (case-insensitive)."""
    groups = list(groups)
    for group in groups:
        if group.unit == query:
            return group
    lowered = query.lower()
    matches = [g for g in groups if g.label.lower() == lowered]
    if not matches:
        matches = [g for g in groups if lowered in g.label.lower()]
    if len(matches) == 1:
        return matches[0]
    if matches:
        # Prefer the biggest of several same-named instances
        return max(matches, key=lambda g: g.total)
    return None


# ---------------------------------------------------------------------------
# Desktop entries (freedesktop.org Desktop Entry Specification)
# ---------------------------------------------------------------------------


def _unescape_value(value: str) -> str:
    """Key-file level escapes: \\s \\n \\t \\r \\\\ (spec section 'Value types')."""
    out = []
    chars = iter(value)
    for char in chars:
        if char != "\\":
            out.append(char)
            continue
        nxt = next(chars, "")
        out.append({"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}.get(nxt, "\\" + nxt))
    return "".join(out)


def read_desktop_entry(path: Path) -> dict[str, str]:
    """Return the [Desktop Entry] group (untranslated keys only)."""
    entry: dict[str, str] = {}
    in_group = False
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return entry
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_group = line == "[Desktop Entry]"
            continue
        if not in_group or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if "[" in key:  # localized variant, e.g. Name[fr]
            continue
        entry[key] = _unescape_value(value.strip())
    return entry


class ExecParseError(ValueError):
    pass


def split_exec(exec_value: str) -> list[str]:
    """Split an Exec value into arguments following the spec's quoting rules.

    Arguments are separated by spaces. Double quotes group an argument; inside
    them a backslash escapes one of: " ` $ \\ . Field codes are kept as-is
    here and handled by expand_field_codes().
    """
    args: list[str] = []
    current: list[str] = []
    in_quotes = False
    have_arg = False
    index = 0
    while index < len(exec_value):
        char = exec_value[index]
        if in_quotes:
            if char == "\\" and index + 1 < len(exec_value) and exec_value[index + 1] in '"`$\\':
                current.append(exec_value[index + 1])
                index += 2
                continue
            if char == '"':
                in_quotes = False
            else:
                current.append(char)
        elif char == '"':
            in_quotes = True
            have_arg = True
        elif char in " \t":
            if have_arg or current:
                args.append("".join(current))
                current = []
                have_arg = False
        else:
            current.append(char)
            have_arg = True
        index += 1
    if in_quotes:
        raise ExecParseError(f"unterminated quote in Exec: {exec_value!r}")
    if have_arg or current:
        args.append("".join(current))
    return args


_FIELD_CODES = set("fFuUdDnNvm")


def expand_field_codes(args: list[str], entry: dict[str, str], path: Optional[Path]) -> list[str]:
    """Drop file/URL field codes (no files are passed), expand %i %c %k, %% -> %."""
    out: list[str] = []
    for arg in args:
        if arg == "%i":
            if entry.get("Icon"):
                out.extend(["--icon", entry["Icon"]])
            continue
        if len(arg) == 2 and arg[0] == "%" and arg[1] in _FIELD_CODES:
            continue
        result = []
        index = 0
        while index < len(arg):
            char = arg[index]
            if char == "%" and index + 1 < len(arg):
                code = arg[index + 1]
                if code == "%":
                    result.append("%")
                elif code == "c":
                    result.append(entry.get("Name", ""))
                elif code == "k":
                    result.append(str(path) if path else "")
                elif code in _FIELD_CODES or code == "i":
                    pass  # embedded field code: drop it
                else:
                    result.append(char + code)
                index += 2
                continue
            result.append(char)
            index += 1
        out.append("".join(result))
    return out


def data_dirs() -> list[Path]:
    home = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local/share")
    dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return [Path(home)] + [Path(d) for d in dirs.split(":") if d]


def find_desktop_file(desktop_id: str, search: Optional[list[Path]] = None) -> Optional[Path]:
    """Locate a desktop file by ID (foo.desktop, vendor-foo.desktop) or path."""
    candidate = Path(desktop_id)
    if candidate.is_absolute() or "/" in desktop_id:
        return candidate if candidate.is_file() else None
    if not desktop_id.endswith(".desktop"):
        desktop_id += ".desktop"
    for base in search if search is not None else data_dirs():
        apps = base / "applications"
        direct = apps / desktop_id
        if direct.is_file():
            return direct
        # IDs map '-' to subdirectories: kde4-foo.desktop -> kde4/foo.desktop
        parts = desktop_id.split("-")
        for split in range(1, len(parts)):
            nested = apps.joinpath(*parts[:split], "-".join(parts[split:]))
            if nested.is_file():
                return nested
    return None


@dataclass
class LaunchSpec:
    argv: list[str]
    name: str
    workdir: Optional[str] = None


def desktop_launch_spec(
    path: Path, terminal_cmd: tuple[str, ...] = ("wraith-terminal", "--standalone", "-e")
) -> LaunchSpec:
    entry = read_desktop_entry(path)
    exec_value = entry.get("Exec")
    if not exec_value:
        raise ExecParseError(f"{path}: no Exec= line")
    argv = expand_field_codes(split_exec(exec_value), entry, path)
    if not argv:
        raise ExecParseError(f"{path}: empty Exec= line")
    if entry.get("Terminal", "false").strip().lower() == "true":
        argv = list(terminal_cmd) + argv
    name = path.name[: -len(".desktop")] if path.name.endswith(".desktop") else path.name
    return LaunchSpec(argv=argv, name=name, workdir=entry.get("Path") or None)


# ---------------------------------------------------------------------------
# Program names for wraith-run
# ---------------------------------------------------------------------------

_WRAPPERS = {"env", "sh", "bash", "dash", "zsh", "nice", "ionice", "nohup", "setsid",
             "wraith-terminal", "x-terminal-emulator", "foot", "footclient", "exec"}


def program_name(argv: list[str]) -> str:
    """Pick a readable name for a command line.

    Skips launch wrappers and env assignments: `env FOO=1 nice -n5 foo --x`
    gives "foo"; `sh -c 'foo bar'` gives "foo"; `java -jar app.jar` gives "app".
    """
    index = 0
    while index < len(argv):
        arg = argv[index]
        base = os.path.basename(arg)
        if "=" in arg and not arg.startswith("-") and index > 0:
            index += 1
            continue
        if base in ("sh", "bash", "dash", "zsh") and index + 2 < len(argv) and argv[index + 1] == "-c":
            inner = argv[index + 2].split()
            return program_name(inner) if inner else base
        if base in _WRAPPERS or arg.startswith("-"):
            index += 1
            # skip option values for nice/ionice (-n 5)
            if base in ("nice", "ionice") and index < len(argv) and argv[index] == "-n":
                index += 2
            continue
        if base.startswith("java") and "-jar" in argv[index:]:
            jar_at = argv.index("-jar", index)
            if jar_at + 1 < len(argv):
                jar = os.path.basename(argv[jar_at + 1])
                return jar[:-4] if jar.endswith(".jar") else jar
        if base.startswith("python") and index + 1 < len(argv):
            nxt = argv[index + 1]
            if nxt == "-m" and index + 2 < len(argv):
                return argv[index + 2]
            if not nxt.startswith("-"):
                return os.path.basename(nxt).removesuffix(".py")
        return base
    return os.path.basename(argv[0]) if argv else "app"
