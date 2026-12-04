"""Windows-specific behaviour of the first-run setup (decisions 0017, 0018) — runs
without QGIS, in CI on Linux and Windows."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages" / "hcd-qgis"))

from hcd_qgis import deps


@pytest.mark.parametrize("plat, env, expected", [
    ("darwin", {}, os.path.expanduser("~/Library/Application Support/QGIS")),
    ("win32", {"APPDATA": r"C:\Users\xun\AppData\Roaming"},
     os.path.join(r"C:\Users\xun\AppData\Roaming", "QGIS")),
    ("linux", {"XDG_DATA_HOME": "/home/x/.data"}, os.path.join("/home/x/.data", "QGIS")),
])
def test_user_dir_per_platform_outside_qgis(monkeypatch, plat, env, expected):
    monkeypatch.delenv("HCD_QGIS_DEPS_BASE", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(sys, "platform", plat)
    monkeypatch.setitem(sys.modules, "qgis", None)   # not inside QGIS
    assert deps.qgis_user_dir() == expected


def test_0_4_1_windows_folder_is_still_read(monkeypatch, tmp_path):
    """0.4.1's install_hcd.py put anthropic in %APPDATA%\\QGIS\\hcd-deps."""
    monkeypatch.setenv("HCD_QGIS_DEPS_BASE", str(tmp_path))
    assert deps.folders().legacy_deps == str(tmp_path / "hcd-deps")


BLOCK = ("ImportError: DLL load failed while importing _ogr: An Application Control "
         "policy has blocked this file.")


def test_windows_block_is_recognised():
    assert deps.windows_blocked(BLOCK)
    assert not deps.windows_blocked("ImportError: No module named '_ogr'")


def test_windows_block_is_not_queued_for_pip(monkeypatch):
    req = next(r for r in deps.REQUIREMENTS if r.dist == "pyogrio")

    def boom(name):
        raise ImportError(BLOCK)

    monkeypatch.setattr(deps.importlib, "import_module", boom)
    s = deps.check_one(req)
    assert s.state == "blocked" and "Windows blocked" in s.line()
    p = deps.plan([s])
    assert p.windows == [s] and not p.override and not p.deps
    assert not deps.ready([s])


def test_files_in_use():
    assert deps.files_in_use("PermissionError: [WinError 5] Access is denied: "
                             "'C:\\\\...\\\\pydantic_core\\\\_pydantic_core.cp312-win_amd64.pyd'")
    assert deps.files_in_use("[WinError 32] The process cannot access the file because "
                             "it is being used by another process")
    assert not deps.files_in_use("No matching distribution found for anthropic")


@pytest.mark.parametrize("script", ["link_plugin.py", "qgis_env_check.py"])
def test_scripts_run_in_qgis_are_ascii(script):
    """QGIS's console editor reads a script with the system code page on Windows."""
    (ROOT / "scripts" / script).read_bytes().decode("ascii")
