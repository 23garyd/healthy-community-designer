"""Where the plugin looks for side-loaded packages (decision 0017) — runs without QGIS."""
import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


paths = _load("hcd_paths", ROOT / "packages" / "hcd-qgis" / "hcd_qgis" / "_paths.py")


@pytest.mark.parametrize("plat, env, expected", [
    ("darwin", {}, os.path.expanduser("~/Library/Application Support/QGIS")),
    ("win32", {"APPDATA": r"C:\Users\xun\AppData\Roaming"},
     os.path.join(r"C:\Users\xun\AppData\Roaming", "QGIS")),
    ("linux", {"XDG_DATA_HOME": "/home/x/.data"}, os.path.join("/home/x/.data", "QGIS")),
])
def test_deps_base_per_platform(monkeypatch, plat, env, expected):
    monkeypatch.delenv("HCD_QGIS_DEPS_BASE", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(sys, "platform", plat)
    assert paths.deps_base() == expected
    assert paths.deps_dir() == os.path.join(expected, "hcd-deps")
    assert paths.override_dir() == os.path.join(expected, "hcd-override")


def test_env_override_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("HCD_QGIS_DEPS_BASE", str(tmp_path))
    assert paths.deps_base() == str(tmp_path)


def test_scripts_carry_the_same_rule():
    """install_hcd.py and qgis_env_check.py run without the plugin, so they keep a copy
    of deps_base(); the three must agree."""
    body = [ln.strip() for ln in (ROOT / "packages/hcd-qgis/hcd_qgis/_paths.py")
            .read_text(encoding="utf-8").split("def deps_base")[1].split("\ndef ")[0]
            .splitlines()[1:] if ln.strip()]
    for script in ("install_hcd.py", "qgis_env_check.py"):
        text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
        for line in body:
            assert line in text, f"{script} differs from _paths.deps_base: {line}"


@pytest.mark.parametrize("script", ["install_hcd.py", "qgis_env_check.py"])
def test_scripts_run_in_qgis_are_ascii(script):
    """QGIS on Windows may read a script with the system code page."""
    (ROOT / "scripts" / script).read_bytes().decode("ascii")
