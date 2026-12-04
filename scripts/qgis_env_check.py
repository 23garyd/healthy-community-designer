"""Is the HCD scientific stack importable inside QGIS's embedded Python?

Promoted from spike 002 (decision 0005). Re-run on every new QGIS release we support -
the bundled package set, and so the hcd-override list, can change between point releases.
For testers the plugin's setup window (Copy report) replaces it (decision 0018); this
stays as a developer tool.

Run it:
  * QGIS: Plugins > Python Console > Show Editor > Open Script... > this file > Run
    (the side-load folders are added to sys.path below, so no plugin needs to be loaded)
  * any Python:            python scripts/qgis_env_check.py   (baseline for comparison)

Prints a table and writes env_check_<qgis-version>.json next to this file (or to your
home folder when exec()'d). Commit the JSON to docs/decisions/evidence/.
Pure stdlib + optional qgis imports, so it never fails on the thing it is testing.
Plain ASCII: QGIS on Windows may read scripts with the system code page.
"""
from __future__ import annotations

import importlib
import json
import os
import pathlib
import platform
import sys
import time

# (import name, pip/conda name, needed from milestone). Only the modules in REQUIRED
# decide the verdict; the rest are for later milestones or optional providers.
STACK = [
    ("numpy", "numpy", "M1"),
    ("pandas", "pandas", "M1"),
    ("shapely", "shapely", "M1"),
    ("pyproj", "pyproj", "M1"),
    ("osgeo.gdal", "gdal", "M1"),
    ("pyogrio", "pyogrio", "M1"),
    ("geopandas", "geopandas", "M1"),
    ("requests", "requests", "M1"),
    ("pydantic", "pydantic", "M1"),
    ("duckdb", "duckdb", "M1"),
    ("networkx", "networkx", "M2"),
    ("pandana", "pandana", "M2"),
    ("pulp", "pulp", "M4"),
    ("anthropic", "anthropic", "M3"),
]
# duckdb: Overture buildings for a new city (the sample data does not need it);
# pandana, pulp: not used by v0.4.
OPTIONAL = {"duckdb", "pandana", "pulp"}


def _add_side_load_paths() -> None:
    """Mirror hcd_qgis/deps.py add_paths(): override folders prepended, deps appended,
    the 0.4.2 per-Python folders first, then the 0.4.0/0.4.1 ones."""
    base = _deps_base()
    root = os.path.join(base, "hcd", f"py{sys.version_info[0]}.{sys.version_info[1]}")
    for ov in (os.path.join(base, "hcd-override"), os.path.join(root, "override")):
        if os.path.isdir(ov) and ov not in sys.path:
            sys.path.insert(0, ov)
    for d in (os.path.join(root, "deps"), _deps_dir()):
        if os.path.isdir(d) and d not in sys.path:
            sys.path.append(d)


def _qgis_info() -> dict:
    try:
        from qgis.core import Qgis
        from qgis.PyQt.QtCore import QT_VERSION_STR
        return dict(qgis=Qgis.version(), qt=QT_VERSION_STR, inside_qgis=True)
    except Exception:  # noqa: BLE001
        return dict(qgis=None, qt=None, inside_qgis=False)


def _probe(mod: str) -> dict:
    t = time.perf_counter()
    try:
        m = importlib.import_module(mod)
        ver = getattr(m, "__version__", None) or getattr(m, "VersionInfo", lambda: None)()
        return dict(ok=True, version=str(ver) if ver else "?",
                    path=str(getattr(m, "__file__", "") or ""),
                    ms=round(1000 * (time.perf_counter() - t)))
    except Exception as e:  # noqa: BLE001  (ImportError, but also broken DLL/dylib loads)
        return dict(ok=False, error=f"{type(e).__name__}: {e}"[:300])


def _deps_base() -> str:
    """QGIS's per-user folder; same rule as hcd_qgis/deps.py qgis_user_dir()."""
    env = os.environ.get("HCD_QGIS_DEPS_BASE", "").strip()
    if env:
        return env
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/QGIS")
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA") or os.path.expanduser(r"~\AppData\Roaming")
        return os.path.join(appdata, "QGIS")
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(data, "QGIS")


def _deps_dir() -> str:
    return os.path.join(_deps_base(), "hcd-deps")


def _dist_versions(folder: str) -> dict:
    """{normalised_name: version} from *.dist-info folders, without importing anything."""
    out = {}
    try:
        for n in os.listdir(folder):
            if n.endswith(".dist-info"):
                name, _, ver = n[:-10].rpartition("-")
                out[name.lower().replace("-", "_")] = ver
    except OSError:
        pass
    return out


def shadow_report() -> list:
    """Packages installed in hcd-deps that QGIS's bundled copy shadows (bundled wins).

    Uses find_spec only, so it works even when importing the package would crash.
    """
    import importlib.util
    deps = _deps_dir()
    if not os.path.isdir(deps):
        return []
    ours = _dist_versions(deps)
    rows = []
    for top in sorted(os.listdir(deps)):
        path = os.path.join(deps, top)
        if top.startswith((".", "_")) or top.endswith((".dist-info", ".data")) \
                or not os.path.isdir(path) or top == "bin":
            continue
        try:
            spec = importlib.util.find_spec(top)
        except Exception:  # noqa: BLE001
            spec = None
        origin = (spec.origin or "") if spec else ""
        ov = os.path.join(os.path.dirname(deps), "hcd-override")
        if origin.startswith(ov):
            continue  # deliberately overridden (decision 0005), not shadowed
        if origin and not origin.startswith(deps):
            site = origin.split(top)[0]
            theirs = _dist_versions(site)
            rows.append(dict(package=top, deps_version=ours.get(top.lower(), "?"),
                             bundled_version=theirs.get(top.lower(), "?"),
                             bundled_origin=origin))
    return rows


def _out_dir() -> pathlib.Path:
    try:
        return pathlib.Path(__file__).resolve().parent
    except NameError:  # exec()'d in the console: no __file__
        return pathlib.Path.home()


def run(write: bool = True) -> dict:
    _add_side_load_paths()
    info = _qgis_info()
    report = dict(
        when=time.strftime("%Y-%m-%d %H:%M:%S"),
        **info,
        python=sys.version.split()[0],
        executable=sys.executable,
        prefix=sys.prefix,
        platform=platform.platform(),
        machine=platform.machine(),
        sys_path=list(sys.path),
        pythonhome=os.environ.get("PYTHONHOME"),
        pythonpath=os.environ.get("PYTHONPATH"),
        conda_prefix=os.environ.get("CONDA_PREFIX"),
        hcd_override=sorted(os.listdir(os.path.join(os.path.dirname(_deps_dir()), "hcd-override")))
        if os.path.isdir(os.path.join(os.path.dirname(_deps_dir()), "hcd-override")) else [],
        modules={},
    )
    for mod, pkg, ms in STACK:
        report["modules"][mod] = dict(package=pkg, milestone=ms, **_probe(mod))

    report["shadowed"] = shadow_report()
    missing = [v["package"] for v in report["modules"].values() if not v["ok"]]
    required_missing = [m for m in missing if m not in OPTIONAL]
    report["missing"] = missing
    report["required_missing"] = required_missing
    report["verdict"] = ("ALL REQUIRED PRESENT" if not required_missing
                         else f"MISSING {len(required_missing)} REQUIRED")

    lines = [
        "=" * 72,
        f"HCD env check - QGIS {info['qgis'] or '(not in QGIS)'} - Qt {info['qt'] or '-'}"
        f" - Python {report['python']} ({report['machine']}, {platform.system()})",
        f"interpreter: {report['executable']}",
        "=" * 72,
    ]
    for mod, v in report["modules"].items():
        mark = "OK" if v["ok"] else ("--" if v["package"] in OPTIONAL else "XX")
        detail = v.get("version") if v["ok"] else v["error"]
        if not v["ok"] and v["package"] in OPTIONAL:
            detail = "(optional) " + detail
        lines.append(f" [{mark}] {mod:<12} {v['milestone']:<3} {detail}")
    if report["shadowed"]:
        lines.append("-" * 72)
        lines.append("hcd-deps packages SHADOWED by QGIS's bundled copy (bundled wins):")
        for r in report["shadowed"]:
            flag = "  " if r["deps_version"] == r["bundled_version"] else "!!"
            lines.append(f" {flag} {r['package']:<22} bundled {r['bundled_version']:<10}"
                         f" hcd-deps {r['deps_version']}")
    lines.append("-" * 72)
    lines.append(f"VERDICT: {report['verdict']}")
    report["hcd_deps_dir"] = _deps_dir()
    report["hcd_deps_on_path"] = _deps_dir() in sys.path
    if required_missing:
        lines.append("Install them with the plugin's setup window (Plugins > Healthy Community")
        lines.append("Designer > Set up Python packages...), then restart QGIS and re-run.")
    report["text"] = "\n".join(lines)

    if write:
        tag = (info["qgis"] or "noqgis").split("-")[0].replace(".", "_")
        dest = _out_dir() / f"env_check_{tag}.json"
        try:
            dest.write_text(json.dumps(report, indent=2))
            report["written_to"] = str(dest)
            report["text"] += f"\nreport -> {dest}"
        except OSError as e:
            report["text"] += f"\n(could not write report: {e})"

    print(report["text"])
    return report


if __name__ == "__main__":  # also true when exec()'d in the QGIS Python console
    run()
