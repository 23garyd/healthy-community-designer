"""Build the one-file plugin for testers: ``dist/hcd_qgis-<version>.zip`` (decision 0018).

Install it in any QGIS 3.44+ on Windows, macOS or Linux with
Plugins ▸ Manage and Install Plugins ▸ Install from ZIP. It contains

    hcd_qgis/                the plugin (GPL-2.0-or-later)
    hcd_qgis/_core/hcd_core  the headless core (Apache-2.0, licence alongside)
    hcd_qgis/data/samples/   the Syracuse study package (unless --no-samples)

Python packages QGIS lacks are not in the ZIP: they depend on the computer, so the
plugin's first-run setup installs them (hcd_qgis/deps.py).

    python scripts/build_plugin_zip.py                       # samples from data/samples
    python scripts/build_plugin_zip.py --samples hcd-sample-data-syracuse.zip
    python scripts/build_plugin_zip.py --no-samples
    python scripts/build_plugin_zip.py --repo-url https://…/releases/download/0.5.0
                                                             # also dist/plugins.xml

``plugins.xml`` is the update feed: QGIS's Plugin Manager reads it from a fixed address
(…/releases/latest/download/plugins.xml) and offers **Upgrade** when a newer version is
out, so testers never handle a ZIP again.
"""
from __future__ import annotations

import argparse
import configparser
import fnmatch
import os
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "packages" / "hcd-qgis" / "hcd_qgis"
CORE = ROOT / "packages" / "hcd-core" / "src" / "hcd_core"
SKIP = ("__pycache__", "*.pyc", "*.pyo", ".DS_Store", "*.aux.xml")
PLUGIN_SKIP = SKIP + ("tests", "_core", "data")   # a dev checkout may hold local copies
SAMPLE_FILES = ("syracuse_city.gpkg", "syracuse_city_suitability.tif",
                "syracuse_city_quality.json", "syracuse_city_zoning_codes.json")


def metadata() -> dict[str, str]:
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(PLUGIN / "metadata.txt", encoding="utf-8")
    return dict(cp["general"])


def version() -> str:
    return metadata()["version"]


def feed(out_dir: Path, url: str) -> Path:
    """``plugins.xml`` for this version; the ZIP is downloaded from the folder ``url``."""
    m, v = metadata(), version()
    fields = {
        "description": m["description"], "about": m["about"], "version": v,
        "qgis_minimum_version": m["qgisminimumversion"],
        "qgis_maximum_version": m["qgismaximumversion"],
        "homepage": m.get("homepage", ""), "author_name": m["author"],
        # QGIS takes the plugin's folder name from this, up to the first dot
        "file_name": f"hcd_qgis.{v}.zip",
        "download_url": f"{url.rstrip('/')}/hcd_qgis-{v}.zip",
        # listed as stable: experimental plugins are hidden unless a setting is changed
        "experimental": "False", "deprecated": "False", "tags": m["tags"],
        "changelog": m["changelog"].strip(),
    }
    body = "\n".join(f"    <{k}>{escape(x)}</{k}>" for k, x in fields.items())
    out = out_dir / "plugins.xml"
    out.write_text(f"<?xml version='1.0' encoding='UTF-8'?>\n<plugins>\n"
                   f"  <pyqgis_plugin name={quoteattr(m['name'])} version={quoteattr(v)}>\n"
                   f"{body}\n  </pyqgis_plugin>\n</plugins>\n", encoding="utf-8")
    print(out)
    return out


def _walk(src: Path, skip=SKIP):
    for dirpath, dirnames, filenames in os.walk(src):
        top = Path(dirpath) == src
        dirnames[:] = sorted(d for d in dirnames if not any(
            fnmatch.fnmatch(d, p) for p in (skip if top else SKIP)))
        for f in sorted(filenames):
            if not any(fnmatch.fnmatch(f, p) for p in SKIP):
                p = Path(dirpath) / f
                yield p, p.relative_to(src)


def build(out_dir: Path, samples: Path | None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"hcd_qgis-{version()}.zip"
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p, rel in _walk(PLUGIN, PLUGIN_SKIP):
            z.write(p, f"hcd_qgis/{rel.as_posix()}")
            n += 1
        for p, rel in _walk(CORE):
            z.write(p, f"hcd_qgis/_core/hcd_core/{rel.as_posix()}")
            n += 1
        z.write(ROOT / "LICENSE", "hcd_qgis/LICENSE")
        z.write(ROOT / "LICENSES" / "LICENSE-Apache-2.0.txt", "hcd_qgis/_core/LICENSE")
        if samples is not None:
            n += _add_samples(z, samples)
    print(f"{out}  ({n} files, {out.stat().st_size / 1e6:.1f} MB)")
    return out


def _add_samples(z: zipfile.ZipFile, samples: Path) -> int:
    dest = "hcd_qgis/data/samples/"
    if samples.suffix == ".zip":
        with zipfile.ZipFile(samples) as src:
            names = {Path(i).name: i for i in src.namelist()}
            missing = [f for f in SAMPLE_FILES if f not in names]
            if missing:
                sys.exit(f"{samples} lacks {', '.join(missing)}")
            for f in SAMPLE_FILES:
                # the small text files are in the repository, and newer there than in the
                # sample ZIP of an earlier release
                ours = ROOT / "data" / "samples" / f
                z.writestr(dest + f, ours.read_bytes() if f.endswith(".json")
                           and ours.exists() else src.read(names[f]))
    else:
        missing = [f for f in SAMPLE_FILES if not (samples / f).exists()]
        if missing:
            sys.exit(f"{samples} lacks {', '.join(missing)} — download "
                     "hcd-sample-data-syracuse.zip from the release, or pass --no-samples")
        for f in SAMPLE_FILES:
            z.write(samples / f, dest + f)
    return len(SAMPLE_FILES)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "dist")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--samples", type=Path, default=ROOT / "data" / "samples",
                   help="folder or hcd-sample-data-*.zip (default: data/samples)")
    g.add_argument("--no-samples", action="store_true")
    ap.add_argument("--repo-url", help="address of the release's files; also write "
                                       "plugins.xml, the Plugin Manager's update feed")
    a = ap.parse_args()
    build(a.out, None if a.no_samples else a.samples)
    if a.repo_url:
        feed(a.out, a.repo_url)


if __name__ == "__main__":
    main()
