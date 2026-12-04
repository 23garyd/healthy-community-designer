"""First-run Python setup for the plugin, on any OS (decisions 0017, 0018).

QGIS runs plugins in its own Python. Which packages that Python has depends on the
platform and the installer (macOS DMG, Windows standalone / OSGeo4W, Linux distro), and a
point release can ship one broken (QGIS 3.44.14 on macOS bundles a pydantic that cannot
import — decision 0005). This module finds out what is missing in the QGIS that is
running and installs it, so nobody has to run a script in a terminal.

Two side-load folders per Python version, under QGIS's user folder
(``~/Library/Application Support/QGIS`` · ``%APPDATA%\\QGIS`` · ``~/.local/share/QGIS``)::

    hcd/py3.12/override   PREPENDED to sys.path — only packages QGIS bundles broken or
                          too old; kept minimal (anything pip also pulled in that QGIS
                          already has at the same version is pruned)
    hcd/py3.12/deps       APPENDED — packages QGIS lacks; QGIS's own copy always wins

The macOS folders from 0.4.0 (``hcd-override`` / ``hcd-deps`` beside them) are still
honoured, so an existing setup keeps working.

How pip is run, first that works:
  1. QGIS's own Python interpreter as a separate process (Windows: ``apps/Python3xx``),
  2. pip inside QGIS's Python, on a worker thread,
  3. another Python 3 on the machine, cross-installing wheels tagged for QGIS's Python.
Only wheels are installed (``--only-binary=:all:``) — nothing is compiled.

Pure standard library and importable without QGIS, so it can be unit-tested and so it
can never fail on the thing it is checking.
"""
from __future__ import annotations

import importlib
import importlib.metadata as md
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

PYVER = f"{sys.version_info[0]}.{sys.version_info[1]}"
MIN_PYTHON = (3, 12)


# ── what the plugin needs ────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Req:
    module: str          # import name
    dist: str            # pip name
    minimum: str = ""    # lowest version that works ("" = any)
    below: str = ""      # first version that does not ("" = none)
    purpose: str = ""
    installable: bool = True   # False: part of QGIS itself, cannot be pip-installed
    optional: bool = False     # True: only one feature needs it; the panel opens without

    @property
    def spec(self) -> str:
        s = self.dist
        parts = [f">={self.minimum}" if self.minimum else "", f"<{self.below}" if self.below
                 else ""]
        return s + ",".join(p for p in parts if p)


# Mirrors packages/hcd-core/pyproject.toml (test_deps.py keeps them in step).
REQUIREMENTS: tuple[Req, ...] = (
    Req("osgeo.gdal", "gdal", purpose="reading rasters", installable=False),
    Req("numpy", "numpy", "1.26", purpose="arrays"),
    Req("pandas", "pandas", "2.0", purpose="tables"),
    Req("shapely", "shapely", "2.0", purpose="geometry"),
    Req("pyproj", "pyproj", "3.6", purpose="map projections"),
    Req("pyogrio", "pyogrio", "0.9", purpose="reading GeoPackages"),
    Req("geopandas", "geopandas", "1.0", purpose="geographic tables"),
    Req("requests", "requests", "2.31", purpose="downloading data"),
    Req("networkx", "networkx", "3.2", purpose="street networks"),
    Req("pydantic", "pydantic", "2.13", "3", purpose="data checks"),
    Req("anthropic", "anthropic", "0.40", purpose="Design with AI", optional=True),
)


# ── where packages go ────────────────────────────────────────────────────────────────
def qgis_user_dir() -> str:
    """QGIS's per-user folder (the one holding ``QGIS3/profiles``)."""
    env = os.environ.get("HCD_QGIS_DEPS_BASE")
    if env:
        return env
    try:  # inside QGIS: ask it (…/QGIS/QGIS3/profiles/<name>/)
        from qgis.core import QgsApplication

        up = user_dir_from_profile(QgsApplication.qgisSettingsDirPath())
        if up:
            return up
    except Exception:  # noqa: BLE001, S110 — not in QGIS, or too early
        pass
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/QGIS")
    if sys.platform == "win32":
        return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "QGIS")
    return os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")),
                        "QGIS")


def user_dir_from_profile(profile_dir: str) -> str:
    """``…/QGIS/QGIS3/profiles/default/`` → ``…/QGIS`` ('' if it isn't shaped like that)."""
    if not profile_dir:
        return ""
    p = os.path.normpath(profile_dir)
    profiles = os.path.dirname(p)
    if os.path.basename(profiles) != "profiles":
        return ""
    root = os.path.dirname(profiles)               # …/QGIS3 (or a custom profiles root)
    return os.path.dirname(root) if re.fullmatch(r"QGIS\d*", os.path.basename(root)) \
        else root


@dataclass(frozen=True)
class Folders:
    override: str
    deps: str
    legacy_override: str
    legacy_deps: str

    def prepend(self) -> list[str]:
        return [self.override, self.legacy_override]

    def append(self) -> list[str]:
        return [self.deps, self.legacy_deps]


def folders(base: str | None = None) -> Folders:
    base = base or qgis_user_dir()
    root = os.path.join(base, "hcd", f"py{PYVER}")
    return Folders(os.path.join(root, "override"), os.path.join(root, "deps"),
                   os.path.join(base, "hcd-override"), os.path.join(base, "hcd-deps"))


def add_paths(f: Folders | None = None) -> None:
    """Put the side-load folders on sys.path (idempotent). Runs at plugin import."""
    f = f or folders()
    for p in reversed(f.prepend()):
        if os.path.isdir(p) and p not in sys.path:
            sys.path.insert(0, p)
    for p in f.append():
        if os.path.isdir(p) and p not in sys.path:
            sys.path.append(p)
    importlib.invalidate_caches()


# ── checking ─────────────────────────────────────────────────────────────────────────
def vtuple(v: str) -> tuple[int, ...]:
    """'2.13.5' → (2, 13, 5); '1.0rc1' → (1, 0); '3.13.3dev' → (3, 13, 3)."""
    out = []
    for part in str(v).split("+")[0].split("."):
        m = re.match(r"\d+", part)
        if not m:
            break
        out.append(int(m.group()))
    return tuple(out)


def _version(mod, req: Req) -> str:
    v = getattr(mod, "__version__", None)
    if not v:
        try:
            v = md.version(req.dist)
        except md.PackageNotFoundError:
            v = ""
    return str(v or "")


# Windows refuses to load a DLL: Smart App Control or an IT code-integrity policy
# (decision 0017). pip cannot fix that — a reinstalled copy is blocked the same way.
_WINDOWS_BLOCK = ("application control policy", "blocked this file",
                  "winerror 4551", "winerror 1260")


def windows_blocked(error: str) -> bool:
    low = (error or "").lower()
    return any(k in low for k in _WINDOWS_BLOCK)


@dataclass
class Status:
    req: Req
    state: str            # ok | missing | broken | old | new | waiting | blocked
    version: str = ""
    error: str = ""
    origin: str = ""
    needs: str = ""       # for "waiting": the missing requirement it fails on

    @property
    def ok(self) -> bool:
        return self.state == "ok"

    def line(self) -> str:
        r = self.req
        if self.state == "ok":
            return f"{r.dist} {self.version}"
        if self.state == "missing":
            return f"{r.dist}: not installed"
        if self.state == "broken":
            return f"{r.dist} {self.version}: cannot be loaded ({self.error})".strip()
        if self.state == "waiting":
            return f"{r.dist} {self.version}: needs {self.needs} first"
        if self.state == "blocked":
            return f"{r.dist} {self.version}: Windows blocked it (Smart App Control or an IT policy)"
        if self.state == "old":
            return f"{r.dist} {self.version}: too old (need {r.minimum} or later)"
        return f"{r.dist} {self.version}: too new (need below {r.below})"


def check_one(req: Req) -> Status:
    top = req.module.split(".")[0]
    try:
        mod = importlib.import_module(req.module)
    except ModuleNotFoundError as e:
        name = getattr(e, "name", None) or ""
        if name in (top, req.module) or (name and req.module.startswith(name + ".")):
            return Status(req, "missing")
        return Status(req, "broken", _dist_version(req.dist), _short(e), needs=name)
    except Exception as e:  # noqa: BLE001 — anything: a half-installed binary, ABI clash…
        if windows_blocked(str(e)):
            return Status(req, "blocked", _dist_version(req.dist), _short(e))
        return Status(req, "broken", _dist_version(req.dist), _short(e))
    v = _version(mod, req)
    origin = getattr(mod, "__file__", "") or ""
    if req.minimum and v and vtuple(v) < vtuple(req.minimum):
        return Status(req, "old", v, origin=origin)
    if req.below and v and vtuple(v) >= vtuple(req.below):
        return Status(req, "new", v, origin=origin)
    return Status(req, "ok", v, origin=origin)


def _dist_version(dist: str) -> str:
    try:
        return md.version(dist)
    except md.PackageNotFoundError:
        return ""


def _short(e: BaseException) -> str:
    s = f"{type(e).__name__}: {e}".splitlines()[0]
    return s if len(s) < 160 else s[:157] + "…"


def check(reqs=REQUIREMENTS) -> list[Status]:
    out = [check_one(r) for r in reqs]
    # geopandas failing only because pyogrio is missing is fixed by installing pyogrio,
    # not by replacing geopandas
    missing = {s.req.module.split(".")[0]: s.req.dist for s in out if s.state == "missing"}
    for s in out:
        if s.state == "broken" and s.needs.split(".")[0] in missing:
            s.state, s.needs = "waiting", missing[s.needs.split(".")[0]]
    return out


def python_ok() -> bool:
    return sys.version_info[:2] >= MIN_PYTHON


# ── planning ─────────────────────────────────────────────────────────────────────────
@dataclass
class Plan:
    deps: list[str] = field(default_factory=list)       # missing → appended folder
    override: list[str] = field(default_factory=list)   # broken/old → prepended folder
    blocked: list[Status] = field(default_factory=list) # cannot be fixed by pip
    windows: list[Status] = field(default_factory=list) # Windows refuses to load them

    @property
    def empty(self) -> bool:
        return not (self.deps or self.override)

    @property
    def needs_restart(self) -> bool:
        """A broken package may already be half-loaded; only a restart clears it."""
        return bool(self.override)


def plan(statuses: list[Status], include_optional: bool = True) -> Plan:
    p = Plan()
    for s in statuses:
        if s.ok or s.state == "waiting" or (s.req.optional and not include_optional):
            continue
        if s.state == "blocked":
            p.windows.append(s)
        elif not s.req.installable:
            p.blocked.append(s)
        elif s.state == "missing":
            p.deps.append(s.req.spec)
        else:
            p.override.append(s.req.spec)
    return p


def ready(statuses: list[Status]) -> bool:
    """Can the panel open? (Optional packages may still be missing.)"""
    return python_ok() and all(s.ok for s in statuses if not s.req.optional)


# ── what QGIS already has (so pip reuses it rather than bringing other versions) ─────
def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def bundled_versions(skip: set[str] = frozenset()) -> dict[str, str]:
    """{normalised dist name: version} for what this Python can already see, minus our
    own side-load folders and anything in ``skip`` (normalised names)."""
    ours = {os.path.normcase(os.path.normpath(p)) for p in
            folders().prepend() + folders().append()}
    out: dict[str, str] = {}
    for d in md.distributions():
        try:
            name, ver = d.metadata["Name"], d.version
            loc = os.path.normcase(os.path.normpath(str(d.locate_file(""))))
        except Exception:  # noqa: BLE001, S112 — a malformed dist-info
            continue
        if not name or not ver or loc in ours:
            continue
        n = _norm(name)
        if n not in skip and n not in out:
            out[n] = ver
    return out


def pinned_requirements(dists) -> set[str]:
    """Normalised names that the installed copies of ``dists`` pin exactly (``==``) —
    e.g. pydantic pins pydantic-core. When we replace a broken package, its pinned
    partners must be free to change with it, or pip backtracks for minutes."""
    out: set[str] = set()
    for d in dists:
        try:
            reqs = md.requires(d) or []
        except md.PackageNotFoundError:
            continue
        for r in reqs:
            if "extra ==" in r or "extra==" in r:
                continue
            m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)[^;]*?==", r)
            if m:
                out.add(_norm(m.group(1)))
    return out


def installed_versions(target: str) -> dict[str, str]:
    """{normalised name: version} of what pip put in a --target folder."""
    out: dict[str, str] = {}
    if os.path.isdir(target):
        for e in os.listdir(target):
            m = re.match(r"(.+?)-([^-]+)\.dist-info$", e)
            if m:
                out[_norm(m.group(1))] = m.group(2)
    return out


def spec_name(spec: str) -> str:
    return _norm(re.split(r"[<>=!~;\[ ]", spec, maxsplit=1)[0])


def constraints_text(versions: dict[str, str]) -> str:
    good = {n: v for n, v in versions.items() if re.fullmatch(r"[0-9][0-9A-Za-z.+!_-]*", v)}
    return "".join(f"{n}=={v}\n" for n, v in sorted(good.items()))


def prune(target: str, requested: set[str], bundled: dict[str, str]) -> list[str]:
    """Remove from ``target`` every package pip added that QGIS already has at the same
    version and that was not asked for. Keeps the PREPENDED folder from shadowing QGIS's
    own numpy & co. Returns the names removed."""
    removed = []
    if not os.path.isdir(target):
        return removed
    for entry in os.listdir(target):
        if not entry.endswith(".dist-info"):
            continue
        m = re.match(r"(.+?)-([^-]+)\.dist-info$", entry)
        if not m:
            continue
        name, ver = _norm(m.group(1)), m.group(2)
        if name in requested or bundled.get(name) != ver:
            continue
        record = os.path.join(target, entry, "RECORD")
        try:
            with open(record, encoding="utf-8") as f:
                files = [line.split(",")[0] for line in f if line.strip()]
        except OSError:
            continue
        dirs = set()
        for rel in files:
            p = os.path.normpath(os.path.join(target, rel))
            if not p.startswith(os.path.normpath(target) + os.sep):
                continue  # never outside the folder (bin/ scripts written as ../)
            dirs.add(os.path.dirname(p))
            try:
                os.remove(p)
            except OSError:
                pass
        for d in sorted(dirs, key=len, reverse=True):  # drop now-empty package folders
            while d.startswith(os.path.normpath(target) + os.sep):
                try:
                    os.rmdir(d)
                except OSError:
                    break
                d = os.path.dirname(d)
        removed.append(name)
    return removed


# ── finding a pip to run ─────────────────────────────────────────────────────────────
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW


def _probe(exe: str, timeout: float = 25) -> tuple[str, bool] | None:
    """(major.minor, has pip) of an interpreter, or None if it doesn't run."""
    code = ("import sys\ntry:\n import pip; p=1\nexcept Exception:\n p=0\n"
            "print('%d.%d %d' % (sys.version_info[0], sys.version_info[1], p))")
    try:
        r = subprocess.run([exe, "-I", "-c", code], check=False, capture_output=True, text=True,
                           timeout=timeout, env=_child_env(), creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    m = re.fullmatch(r"(\d+\.\d+) ([01])", r.stdout.strip()) if r.returncode == 0 else None
    return (m.group(1), m.group(2) == "1") if m else None


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)          # QGIS's plugin paths are not pip's business
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["PIP_BREAK_SYSTEM_PACKAGES"] = "1"   # Linux distro Pythons; we only use --target
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _same_python_candidates() -> list[str]:
    """Interpreters that should be QGIS's own Python, most likely first."""
    exe_dir = os.path.dirname(sys.executable or "")
    base = sys.base_prefix or sys.prefix
    v = PYVER
    c: list[str] = []
    if sys.platform == "win32":
        c += [os.path.join(base, "python.exe"), os.path.join(sys.prefix, "python.exe"),
              os.path.join(exe_dir, "python.exe"), os.path.join(exe_dir, "python3.exe")]
    else:
        for root in (base, sys.prefix, exe_dir, os.path.join(exe_dir, "..", "Frameworks")):
            c += [os.path.join(root, "bin", f"python{v}"), os.path.join(root, "bin", "python3"),
                  os.path.join(root, f"python{v}"), os.path.join(root, "python3")]
        if sys.platform.startswith("linux"):  # distro QGIS uses the system Python
            c += [shutil.which(f"python{v}") or "", f"/usr/bin/python{v}"]
    if getattr(sys, "_base_executable", "") and "qgis" not in os.path.basename(
            sys._base_executable).lower():
        c.insert(0, sys._base_executable)
    seen, out = set(), []
    for p in c:
        p = os.path.normpath(p) if p else ""
        if p and p not in seen and os.path.isfile(p):
            seen.add(p)
            out.append(p)
    return out


def _other_python_candidates() -> list[str]:
    """Any other Python 3 with pip, for a cross-install. On macOS we never touch
    /usr/bin/python3 unless the developer tools are present (it would pop a dialog)."""
    c: list[str] = []
    if sys.platform == "darwin":
        c += ["/opt/homebrew/bin/python3", "/usr/local/bin/python3",
              "/Library/Developer/CommandLineTools/usr/bin/python3"]
        fw = "/Library/Frameworks/Python.framework/Versions"
        if os.path.isdir(fw):
            c += [os.path.join(fw, d, "bin", "python3") for d in sorted(os.listdir(fw),
                                                                       reverse=True)]
    elif sys.platform == "win32":
        c += [shutil.which("py") or "", shutil.which("python") or ""]
    else:
        c += [shutil.which("python3") or ""]
    return [p for p in dict.fromkeys(c) if p and os.path.isfile(p)
            and "WindowsApps" not in p]  # the Store stub opens the Store instead


def platform_tags(limit: int = 40) -> list[str]:
    """Wheel platform tags this Python accepts, for ``pip --platform`` (cross-install)."""
    try:
        from packaging import tags

        out = []
        for t in tags.sys_tags():
            if t.platform not in out and t.platform != "any":
                out.append(t.platform)
            if len(out) >= limit:
                break
        if out:
            return out
    except Exception:  # noqa: BLE001, S110 — no packaging: guess below
        pass
    m = platform.machine().lower()
    if sys.platform == "darwin":
        arch = "arm64" if m == "arm64" else "x86_64"
        major = int((platform.mac_ver()[0] or "11").split(".")[0])
        return [f"macosx_{v}_0_{arch}" for v in range(major, 10, -1)] + (
            [] if arch == "arm64" else ["macosx_10_9_x86_64"])
    if sys.platform == "win32":
        return ["win_arm64" if "arm" in m else "win_amd64"]
    return [f"manylinux_2_{n}_{m}" for n in range(39, 16, -1)]


@dataclass(frozen=True)
class Runner:
    kind: str           # "process" | "inprocess" | "cross"
    python: str = ""    # interpreter for "process" / "cross"

    def describe(self) -> str:
        return {"process": f"QGIS's Python ({self.python})",
                "inprocess": "pip inside QGIS",
                "cross": f"{self.python}, installing wheels for Python {PYVER}"}[self.kind]


def find_runner() -> Runner | None:
    for exe in _same_python_candidates():
        r = _probe(exe)
        if r and r[0] == PYVER and r[1]:
            return Runner("process", exe)
    try:
        import pip  # noqa: F401

        return Runner("inprocess")
    except Exception:  # noqa: BLE001, S110 — no pip in QGIS
        pass
    for exe in _other_python_candidates():
        r = _probe(exe)
        if r and r[1]:
            return Runner("cross", exe)
    return None


def pip_args(runner: Runner, target: str, specs: list[str], constraints: str = "",
             no_deps: bool = False, proxy: str = "") -> list[str]:
    """Arguments after ``python -m pip`` (or for pip's main())."""
    a = ["install", "--upgrade", "--target", target, "--only-binary=:all:",
         "--disable-pip-version-check", "--no-input", "--progress-bar", "off",
         "--no-warn-script-location"]
    if runner.kind == "cross":
        a += ["--python-version", PYVER, "--implementation", "cp"]
        for t in platform_tags():
            a += ["--platform", t]
    if constraints:
        a += ["--constraint", constraints]
    if no_deps:
        a.append("--no-deps")
    if proxy:
        a += ["--proxy", proxy]
    return a + list(specs)


def command(runner: Runner, args: list[str]) -> list[str]:
    """Full command line for the out-of-process runners."""
    return [runner.python, "-I", "-m", "pip", *args]


def child_env(proxy: str = "") -> dict[str, str]:
    env = _child_env()
    if proxy:
        env.setdefault("HTTPS_PROXY", proxy)
        env.setdefault("HTTP_PROXY", proxy)
    return env


def run_pip_inprocess(args: list[str], write) -> int:
    """Run pip in this Python, sending its output to ``write(str)``. Blocking — call it
    from a worker thread."""
    import contextlib
    import io

    class _W(io.TextIOBase):
        def write(self, s):
            if s:
                write(s)
            return len(s)

    from pip._internal.cli.main import main as pip_main

    w = _W()
    with contextlib.redirect_stdout(w), contextlib.redirect_stderr(w):
        try:
            return int(pip_main(args) or 0)
        except SystemExit as e:  # pip may sys.exit
            return int(e.code or 0)


# ── report (replaces asking people to run scripts/qgis_env_check.py) ─────────────────
def files_in_use(log: str) -> bool:
    """pip could not replace a package because this QGIS has its files open (Windows
    locks loaded .pyd/.dll files; decision 0017)."""
    low = log.lower()
    return any(k in low for k in ("winerror 5", "winerror 32", "access is denied",
                                  "being used by another process"))


def report(statuses: list[Status] | None = None, extra: dict | None = None) -> str:
    statuses = statuses if statuses is not None else check()
    try:
        from qgis.core import Qgis

        qv = Qgis.version()
    except Exception:  # noqa: BLE001
        qv = None
    f = folders()
    d = {
        "qgis": qv, "python": sys.version.split()[0], "executable": sys.executable,
        "prefix": sys.base_prefix, "platform": platform.platform(),
        "machine": platform.machine(), "side_load": f.__dict__,
        "packages": {s.req.dist: (s.version if s.ok else s.line()) for s in statuses},
        "ready": ready(statuses),
    }
    if extra:
        d.update(extra)
    return json.dumps(d, indent=1)
