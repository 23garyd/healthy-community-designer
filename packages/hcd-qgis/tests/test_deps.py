"""First-run setup logic (decision 0018). Pure Python — runs without QGIS, in CI.

The end-to-end path (QGIS without geopandas → Install → panel opens) was run by hand on
QGIS 3.34 / Linux with each way of running pip; see the decision record."""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages" / "hcd-qgis"))

from hcd_qgis import deps


def _pkg(root: Path, name: str, body: str = "", version: str | None = None,
         requires: list[str] = ()) -> None:
    (root / name).mkdir(parents=True)
    (root / name / "__init__.py").write_text(body)
    if version:
        di = root / f"{name}-{version}.dist-info"
        di.mkdir()
        meta = ["Metadata-Version: 2.1", f"Name: {name}", f"Version: {version}"]
        meta += [f"Requires-Dist: {r}" for r in requires]
        (di / "METADATA").write_text("\n".join(meta) + "\n")
        (di / "RECORD").write_text(f"{name}/__init__.py,,\n{di.name}/METADATA,,\n"
                                   f"{di.name}/RECORD,,\n")


@pytest.fixture
def fake_site(tmp_path, monkeypatch):
    site = tmp_path / "site"
    site.mkdir()
    monkeypatch.syspath_prepend(str(site))
    yield site
    for m in [m for m in sys.modules if m.startswith("hcdfake")]:
        del sys.modules[m]


def test_requirements_match_hcd_core_pyproject():
    py = tomllib.loads((ROOT / "packages/hcd-core/pyproject.toml").read_text())
    specs = py["project"]["dependencies"] + py["project"]["optional-dependencies"]["agent"]
    ours = {r.dist: r for r in deps.REQUIREMENTS}
    for spec in specs:
        name = deps.spec_name(spec)
        assert name in ours, f"{name} is a dependency of hcd-core but not checked by setup"
        lo = spec.split(">=")[1].split(",")[0].split()[0].rstrip('"') if ">=" in spec else ""
        assert ours[name].minimum == lo, name
    assert ours["anthropic"].optional and not ours["geopandas"].optional
    assert not ours["gdal"].installable


def test_vtuple():
    assert deps.vtuple("2.13.5") == (2, 13, 5)
    assert deps.vtuple("1.0rc1") == (1, 0)
    assert deps.vtuple("3.13.3dev") == (3, 13, 3)
    assert deps.vtuple("1.2+osgeo") == (1, 2)
    assert deps.vtuple("2.10") > deps.vtuple("2.9")


def test_check_and_plan(fake_site):
    _pkg(fake_site, "hcdfake_ok", "__version__ = '2.1'")
    _pkg(fake_site, "hcdfake_old", "__version__ = '0.9'")
    _pkg(fake_site, "hcdfake_new", "__version__ = '3.0'")
    _pkg(fake_site, "hcdfake_broken", "raise SystemError('core mismatch')", "1.5")
    _pkg(fake_site, "hcdfake_wait", "import hcdfake_missing")
    reqs = (
        deps.Req("hcdfake_ok", "hcdfake-ok", "2.0"),
        deps.Req("hcdfake_old", "hcdfake-old", "1.0"),
        deps.Req("hcdfake_new", "hcdfake-new", "2.0", "3"),
        deps.Req("hcdfake_broken", "hcdfake-broken"),
        deps.Req("hcdfake_wait", "hcdfake-wait"),
        deps.Req("hcdfake_missing", "hcdfake-missing", "1.0"),
        deps.Req("hcdfake_gdal", "hcdfake-gdal", installable=False),
        deps.Req("hcdfake_ai", "hcdfake-ai", optional=True),
    )
    st = {s.req.module: s for s in deps.check(reqs)}
    assert st["hcdfake_ok"].ok and st["hcdfake_ok"].version == "2.1"
    assert st["hcdfake_old"].state == "old"
    assert st["hcdfake_new"].state == "new"
    assert st["hcdfake_broken"].state == "broken" and "core mismatch" in st[
        "hcdfake_broken"].error and st["hcdfake_broken"].version == "1.5"
    # fails only because another requirement is missing → fixed by installing that one
    assert st["hcdfake_wait"].state == "waiting" and st["hcdfake_wait"].needs == "hcdfake-missing"
    assert st["hcdfake_missing"].state == "missing"

    p = deps.plan(list(st.values()))
    assert p.deps == ["hcdfake-missing>=1.0", "hcdfake-ai"]
    assert p.override == ["hcdfake-old>=1.0", "hcdfake-new>=2.0,<3", "hcdfake-broken"]
    assert [b.req.dist for b in p.blocked] == ["hcdfake-gdal"]
    assert p.needs_restart
    assert deps.plan(list(st.values()), include_optional=False).deps == ["hcdfake-missing>=1.0"]
    assert not deps.ready(list(st.values()))


def test_ready_ignores_optional(fake_site):
    _pkg(fake_site, "hcdfake_ok", "__version__ = '2.1'")
    st = deps.check((deps.Req("hcdfake_ok", "hcdfake-ok"),
                     deps.Req("hcdfake_absent", "hcdfake-absent", optional=True)))
    assert deps.ready(st)
    assert deps.plan(st).deps == ["hcdfake-absent"] and not deps.plan(st).needs_restart


def test_pinned_requirements(fake_site):
    _pkg(fake_site, "hcdfake_pyd", version="2.13.4",
         requires=["hcdfake-core==2.46.4", "typing-extensions>=4.14",
                   "email-validator==2.0; extra == 'email'"])
    import importlib

    importlib.invalidate_caches()
    assert deps.pinned_requirements({"hcdfake-pyd"}) == {"hcdfake-core"}
    assert deps.pinned_requirements({"not-installed-anywhere"}) == set()


def test_prune_keeps_requested_and_changed(tmp_path):
    t = tmp_path / "override"
    t.mkdir()
    _pkg(t, "pydantic", version="2.14.4")
    _pkg(t, "pydantic_core", version="2.50.5")
    _pkg(t, "typing_extensions", version="4.16.0")
    gone = deps.prune(str(t), {"pydantic"}, {"pydantic-core": "2.48.0",
                                             "typing-extensions": "4.16.0"})
    assert gone == ["typing-extensions"]
    left = sorted(os.listdir(t))
    assert left == ["pydantic", "pydantic-2.14.4.dist-info", "pydantic_core",
                    "pydantic_core-2.50.5.dist-info"]
    assert deps.installed_versions(str(t)) == {"pydantic": "2.14.4",
                                                "pydantic-core": "2.50.5"}


def test_prune_never_leaves_the_folder(tmp_path):
    t = tmp_path / "override"
    t.mkdir()
    outside = tmp_path / "keep.txt"
    outside.write_text("x")
    _pkg(t, "foo", version="1.0")
    rec = t / "foo-1.0.dist-info" / "RECORD"
    rec.write_text(rec.read_text() + "../keep.txt,,\n")
    deps.prune(str(t), set(), {"foo": "1.0"})
    assert outside.exists() and not (t / "foo").exists()


def test_constraints_text_skips_odd_versions():
    txt = deps.constraints_text({"numpy": "1.26.4", "gdal": "3.8.4", "weird": "(unknown)"})
    assert txt == "gdal==3.8.4\nnumpy==1.26.4\n"


def test_spec_name():
    assert deps.spec_name("pydantic>=2.13,<3") == "pydantic"
    assert deps.spec_name("Typing_Extensions") == "typing-extensions"


def test_user_dir_from_profile():
    n = os.path.normpath   # the function normalises separators for this OS
    assert deps.user_dir_from_profile(
        "/Users/g/Library/Application Support/QGIS/QGIS3/profiles/default/") == \
        n("/Users/g/Library/Application Support/QGIS")
    assert deps.user_dir_from_profile("/opt/qgis-profiles/QGIS3/profiles/work") == \
        n("/opt/qgis-profiles")
    assert deps.user_dir_from_profile(
        "C:/Users/x/AppData/Roaming/QGIS/QGIS3/profiles/default/") == \
        n("C:/Users/x/AppData/Roaming/QGIS")
    # a custom --profiles-path root without the QGIS3 level stays inside that root
    assert deps.user_dir_from_profile("/tmp/QGIS-Test-x/profiles/default/") == \
        n("/tmp/QGIS-Test-x")
    assert deps.user_dir_from_profile("/somewhere/else") == ""
    assert deps.user_dir_from_profile("") == ""


def test_folders_and_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("HCD_QGIS_DEPS_BASE", str(tmp_path))
    f = deps.folders()
    assert f.override == str(tmp_path / "hcd" / f"py{deps.PYVER}" / "override")
    assert f.legacy_deps == str(tmp_path / "hcd-deps")   # 0.4.0 macOS setup still works
    for p in (f.override, f.deps, f.legacy_deps):
        os.makedirs(p)
    monkeypatch.setattr(sys, "path", ["/stdlib"])
    deps.add_paths(f)
    deps.add_paths(f)  # idempotent
    assert sys.path == [f.override, "/stdlib", f.deps, f.legacy_deps]


def test_pip_args():
    a = deps.pip_args(deps.Runner("process", "/py"), "/t", ["x>=1"], constraints="/c.txt")
    assert a[:4] == ["install", "--upgrade", "--target", "/t"]
    assert "--only-binary=:all:" in a and a[-1] == "x>=1" and "--python-version" not in a
    c = deps.pip_args(deps.Runner("cross", "/py3"), "/t", ["x"])
    assert c[c.index("--python-version") + 1] == deps.PYVER and "--platform" in c
    assert deps.command(deps.Runner("process", "/py"), ["install"]) == [
        "/py", "-I", "-m", "pip", "install"]


def test_runner_finds_this_python():
    """In CI 'QGIS's Python' is just this interpreter: the finder must accept it."""
    r = deps.find_runner()
    assert r is not None and r.kind in ("process", "inprocess")


def test_report_is_json():
    import json

    d = json.loads(deps.report([]))
    assert d["python"] == sys.version.split()[0] and "side_load" in d


def test_plugin_zip(tmp_path):
    subprocess.run([sys.executable, str(ROOT / "scripts" / "build_plugin_zip.py"),
                    "--no-samples", "--out", str(tmp_path)], check=True)
    (z,) = tmp_path.glob("hcd_qgis-*.zip")
    names = zipfile.ZipFile(z).namelist()
    assert "hcd_qgis/metadata.txt" in names and "hcd_qgis/deps.py" in names
    assert "hcd_qgis/_core/hcd_core/__init__.py" in names
    assert "hcd_qgis/_core/hcd_core/data/providers/osm.py" in names   # core's data pkg kept
    assert "hcd_qgis/_core/hcd_core/models/catalog/us_cities_by_state.json" in names
    assert "hcd_qgis/_core/LICENSE" in names and "hcd_qgis/LICENSE" in names
    assert not any("__pycache__" in n or "/tests/" in n for n in names)
    assert all(n.startswith("hcd_qgis/") for n in names)  # QGIS needs one top folder


def test_vendored_core_is_used(tmp_path):
    """The ZIP's own hcd_core is put on sys.path when the plugin is imported."""
    subprocess.run([sys.executable, str(ROOT / "scripts" / "build_plugin_zip.py"),
                    "--no-samples", "--out", str(tmp_path)], check=True)
    (z,) = tmp_path.glob("hcd_qgis-*.zip")
    plugins = tmp_path / "plugins"
    zipfile.ZipFile(z).extractall(plugins)
    code = textwrap.dedent(f"""
        import sys; sys.path.insert(0, {str(plugins)!r})
        import hcd_qgis, hcd_core; print(hcd_core.__file__)
    """)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         check=True, env={**os.environ, "HCD_QGIS_DEPS_BASE": str(tmp_path)})
    assert str(plugins / "hcd_qgis" / "_core") in out.stdout


def test_update_feed_points_at_this_version(tmp_path):
    """plugins.xml, which QGIS's Plugin Manager reads to offer Upgrade."""
    import importlib.util
    import xml.etree.ElementTree as ET

    spec = importlib.util.spec_from_file_location(
        "build_plugin_zip", ROOT / "scripts" / "build_plugin_zip.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    x = ET.parse(b.feed(tmp_path, "https://example.org/dl/0.5.0/")).getroot()
    p = x.find("pyqgis_plugin")
    v = b.version()
    assert p.get("version") == p.findtext("version") == v
    assert p.findtext("download_url") == f"https://example.org/dl/0.5.0/hcd_qgis-{v}.zip"
    assert p.findtext("file_name").partition(".")[0] == "hcd_qgis"     # the folder name
    assert p.findtext("experimental") == "False"                       # else it is hidden
