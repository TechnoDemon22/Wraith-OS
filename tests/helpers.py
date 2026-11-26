"""Test helpers: import the image's tools straight from variant/."""

import importlib.machinery
import importlib.util
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VARIANT = REPO / "variant"
CHROOT = VARIANT / "includes.chroot"
BIN = CHROOT / "usr/local/bin"
LIB = CHROOT / "usr/local/lib/wraith"

sys.path.insert(0, str(LIB))
sys.path.insert(0, str(REPO / "tools"))


def load_script(name: str):
    """Import a script without a .py suffix (e.g. usr/local/bin/wraith-tune)."""
    path = BIN / name
    module_name = name.replace("-", "_")
    loader = importlib.machinery.SourceFileLoader(module_name, str(path))
    spec = importlib.util.spec_from_loader(module_name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module  # dataclasses look the module up here
    loader.exec_module(module)
    return module


def load_tool(name: str):
    path = REPO / "tools" / name
    module_name = name.replace("-", "_").removesuffix(".py")
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def rendered_variant() -> Path:
    """A rendered copy of variant/ (tokens replaced), in a temp dir."""
    target = Path(tempfile.mkdtemp(prefix="wraith-variant-"))
    shutil.copytree(VARIANT, target / "variant", symlinks=True)
    subprocess.run(
        [sys.executable, str(REPO / "tools/render.py"), "--env", str(REPO / "branding.env"), str(target / "variant")],
        check=True,
    )
    return target / "variant"


def write_exec(path: Path, text: str) -> Path:
    """Write an executable script (fake commands for tests)."""
    path.write_text(text)
    path.chmod(0o755)
    return path
