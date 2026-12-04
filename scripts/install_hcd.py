# Healthy Community Designer - one-time setup, run INSIDE QGIS (decision 0017).
#
# Works on Windows and macOS. In QGIS:
#   Plugins > Python Console > Show Editor (the notepad icon) > Open Script...
#   > choose this file (scripts/install_hcd.py) > Run Script (green triangle).
# or type in the Python console:
#   exec(open(r'C:\path\to\healthy-community-designer\scripts\install_hcd.py').read())
#
# What it does (safe to run again):
#   1. checks the QGIS and Python versions;
#   2. installs the one Python package QGIS does not include (anthropic, for
#      Design with AI) into HCD's own folder - nothing else on the computer changes.
#      If this QGIS ships a broken pydantic (QGIS 3.44.14 on macOS did), it also
#      installs a matching pair into hcd-override. An existing install is kept: to
#      reinstall, quit QGIS, delete the hcd-deps folder, and run this again;
#   3. links the plugin into your QGIS profile (a directory junction on Windows, a
#      symlink on macOS - no administrator rights needed), and turns it on;
#   4. checks the sample data;
#   5. runs the environment check (scripts/qgis_env_check.py).
# Then restart QGIS.
#
# This file is plain ASCII on purpose: QGIS on Windows may read scripts with the
# system code page, not UTF-8.
# Setup must report every failure to the person, never stop on one, hence the broad
# excepts; exec() runs the environment check from this repository.
# ruff: noqa: BLE001, S110, S102, PLW1510

import importlib
import os
import platform
import shutil
import subprocess
import sys
import time

HCD_PACKAGES = ["anthropic>=0.40"]
# The pair verified with QGIS 3.44's other packages (decision 0005). Installed only
# when the bundled pydantic fails to import.
PYDANTIC_PAIR = ["pydantic==2.13.5", "pydantic-core==2.46.5"]
SAMPLE_FILES = ["syracuse_city.gpkg", "syracuse_city_suitability.tif"]
PLUGIN_NAME = "hcd_qgis"

_report = []


def _say(mark, text):
    line = f"  [{mark}] {text}"
    _report.append(line)
    print(line)
    try:
        from qgis.PyQt.QtWidgets import QApplication
        QApplication.processEvents()
    except Exception:
        pass


def ok(text):
    _say("OK", text)


def warn(text):
    _say("!!", text)


class SetupError(Exception):
    pass


def fail(text):
    _say("XX", text)
    raise SetupError(text)


# ------------------------------------------------------------------ paths
def deps_base():
    """Same as packages/hcd-qgis/hcd_qgis/_paths.py (kept in step by hand)."""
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


def _is_repo(path):
    return bool(path) and os.path.isfile(
        os.path.join(path, "packages", "hcd-qgis", PLUGIN_NAME, "__init__.py"))


def find_repo():
    """The code folder: from this file's location, else ask."""
    candidates = []
    try:
        candidates.append(__file__)
    except NameError:
        pass
    try:
        import inspect
        candidates.append(inspect.currentframe().f_code.co_filename)
    except Exception:
        pass
    for c in candidates:
        if c and not c.startswith("<"):
            root = os.path.dirname(os.path.dirname(os.path.abspath(c)))
            if _is_repo(root):
                return root
    from qgis.PyQt.QtWidgets import QFileDialog
    root = QFileDialog.getExistingDirectory(
        None, "Select the healthy-community-designer folder (the one with README.md)",
        os.path.expanduser("~"))
    if not root:
        fail("No folder chosen.")
    if not _is_repo(root):
        fail(f"{root} is not the healthy-community-designer folder (no packages/hcd-qgis "
             "inside). Choose the folder that contains README.md.")
    return os.path.normpath(root)


# ------------------------------------------------------------------ pip
def _py_version():
    return f"{sys.version_info[0]}.{sys.version_info[1]}"


def _clean_env(for_qgis_python):
    env = dict(os.environ)
    if not for_qgis_python:
        # QGIS's own PYTHONHOME/PYTHONPATH would break another Python.
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    return env


def _run(cmd, env):
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW: no console flashes up
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, **kw)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _same_python(exe, env):
    want = _py_version()
    code, out = _run([exe, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"], env)
    return code == 0 and out.strip().endswith(want)


def _qgis_python_candidates():
    v = _py_version()
    if sys.platform == "win32":
        names = ["python.exe", "python3.exe"]
        dirs = [sys.base_prefix, sys.prefix, sys.exec_prefix]
    else:
        names = ["python" + v, "python3"]
        dirs = [os.path.join(sys.prefix, "bin"), os.path.join(sys.base_prefix, "bin"),
                os.path.join(os.path.dirname(sys.executable), "bin"),
                os.path.dirname(sys.executable)]
    seen = []
    for d in dirs:
        for n in names:
            p = os.path.join(d, n)
            if p not in seen and os.path.isfile(p):
                seen.append(p)
    return seen


def find_pip():
    """-> (pip command, cross-install flags or None, description, environment).

    Prefer QGIS's own Python (wheels then match exactly). Otherwise use another
    Python 3 and ask pip for wheels built for QGIS's Python (the macOS recipe,
    decision 0005)."""
    env = _clean_env(True)
    for exe in _qgis_python_candidates():
        if _same_python(exe, env) and _run([exe, "-m", "pip", "--version"], env)[0] == 0:
            return [exe, "-m", "pip"], None, f"QGIS's own Python ({exe})", env

    env = _clean_env(False)
    others = []
    if sys.platform == "win32":
        launcher = shutil.which("py")
        if launcher:
            others.append([launcher, "-3"])
    for n in ("python3", "python"):
        p = shutil.which(n)
        if p:
            others.append([p])
    for base in others:
        if _run(base + ["-m", "pip", "--version"], env)[0] == 0:
            v = _py_version()
            flags = ["--python-version", v, "--implementation", "cp",
                     "--platform", _platform_tag()]
            return base + ["-m", "pip"], flags, "{} (wheels for QGIS's Python {})".format(
                " ".join(base), v), env
    fail("Could not find pip. On Windows, reinstall QGIS with the standalone installer "
         "from qgis.org. On macOS, run:  xcode-select --install   then run this again.")


def _platform_tag():
    m = platform.machine().lower()
    if sys.platform == "win32":
        return "win_arm64" if m in ("arm64", "aarch64") else "win_amd64"
    if sys.platform == "darwin":
        major = int(platform.mac_ver()[0].split(".")[0] or 11)
        return f"macosx_{major}_0_{'arm64' if m == 'arm64' else 'x86_64'}"
    return f"manylinux2014_{m or 'x86_64'}"


def pip_install(pip, cross, env, target, packages, no_deps=False):
    cmd = pip + ["install", "--upgrade", "--only-binary=:all:", "--target", target]
    if no_deps:
        cmd.append("--no-deps")
    if cross:
        cmd += cross
    cmd += packages
    code, out = _run(cmd, env)
    if code != 0:
        print(out[-3000:])
        if any(s in out for s in ("PermissionError", "WinError 5", "WinError 32",
                                  "Access is denied", "being used by another process")):
            fail("Windows has these files open in QGIS, so pip cannot replace them. "
                 "Quit QGIS, open it again, and run this setup before opening the plugin.")
        fail("pip could not install {} (output above). Check the internet "
             "connection, then run this again.".format(", ".join(packages)))


def installed_version(folder, dist):
    """Version of ``dist`` installed in ``folder`` (from its .dist-info), else None."""
    want = dist.lower().replace("-", "_")
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    for n in names:
        if n.endswith(".dist-info"):
            name, _, ver = n[:-10].rpartition("-")
            if name.lower().replace("-", "_") == want:
                return ver
    return None


def _import_fresh(name):
    for k in list(sys.modules):
        if k == name or k.startswith(name + "."):
            del sys.modules[k]
    importlib.invalidate_caches()
    return importlib.import_module(name)


# ------------------------------------------------------------------ plugin link
def _remove_link(path):
    if os.path.islink(path):
        os.unlink(path)
    elif getattr(os.path, "isjunction", lambda p: False)(path):
        os.rmdir(path)  # removes the junction only, never what it points to
    else:
        return False
    return True


def link_plugin(repo):
    from qgis.core import QgsApplication, QgsSettings

    src = os.path.join(repo, "packages", "hcd-qgis", PLUGIN_NAME)
    plugins = os.path.join(QgsApplication.qgisSettingsDirPath(), "python", "plugins")
    os.makedirs(plugins, exist_ok=True)
    dst = os.path.join(plugins, PLUGIN_NAME)

    if os.path.lexists(dst):
        if os.path.normcase(os.path.realpath(dst)) == os.path.normcase(os.path.realpath(src)):
            ok(f"plugin already linked: {dst}")
            QgsSettings().setValue("PythonPlugins/" + PLUGIN_NAME, True)
            return
        if not _remove_link(dst):
            # a real folder (an old copy): keep it, out of QGIS's way
            old = dst + ".old-" + time.strftime("%Y%m%d-%H%M%S")
            os.rename(dst, old)
            warn(f"an older copy of the plugin was moved to {old}")

    made = None
    if sys.platform == "win32":
        try:
            import _winapi
            _winapi.CreateJunction(src, dst)
            made = "junction"
        except Exception as e:
            print(f"junction failed: {e!r}")
    if made is None:
        try:
            os.symlink(src, dst, target_is_directory=True)
            made = "symlink"
        except OSError as e:
            fail(f"Could not link the plugin into {plugins} ({e}).")
    ok(f"plugin linked ({made}): {dst} -> {src}")
    QgsSettings().setValue("PythonPlugins/" + PLUGIN_NAME, True)
    ok("plugin turned on (Plugins > Manage and Install Plugins > Installed)")


# ------------------------------------------------------------------ steps
def check_qgis():
    try:
        from qgis.core import Qgis
    except ImportError:
        fail("Run this inside QGIS: Plugins > Python Console > Show Editor > "
             "Open Script... > Run Script.")
    v = Qgis.version()
    py = _py_version()
    line = f"QGIS {v}, Python {py}, {platform.system()} {platform.machine()}"
    if v.startswith("3.44"):
        ok(line)
    else:
        warn(line + " - HCD is tested on QGIS 3.44 LTR; continuing anyway.")
    if sys.version_info < (3, 12):
        fail(f"This QGIS has Python {py}; HCD needs 3.12 or newer. Install QGIS 3.44 LTR "
             "from qgis.org.")


def install_packages():
    base = deps_base()
    deps = os.path.join(base, "hcd-deps")
    override = os.path.join(base, "hcd-override")
    os.makedirs(deps, exist_ok=True)

    if override not in sys.path and os.path.isdir(override):
        sys.path.insert(0, override)
    if deps not in sys.path:
        sys.path.append(deps)

    pip, cross, where, env = find_pip()
    ok(f"using pip from {where}")
    print("     installing - this can take a minute ...")

    restart_needed = False
    try:
        importlib.import_module("pydantic")
    except Exception as e:
        warn(f"this QGIS's pydantic does not import ({(str(e).splitlines() or [type(e).__name__])[0][:120]}); installing a matching pair")
        os.makedirs(override, exist_ok=True)
        pip_install(pip, cross, env, override, PYDANTIC_PAIR, no_deps=True)
        if override not in sys.path:
            sys.path.insert(0, override)
        restart_needed = True

    have = installed_version(deps, "anthropic")
    if have:
        # Already there. Do not reinstall: on Windows QGIS may have its compiled
        # files open, and pip cannot replace them until QGIS restarts.
        ok(f"anthropic {have} already installed in {deps}")
        return
    pip_install(pip, cross, env, deps, HCD_PACKAGES)
    try:
        m = _import_fresh("anthropic")
        ok("anthropic {} installed in {}".format(getattr(m, "__version__", "?"), deps))
    except Exception as e:
        if restart_needed:
            warn(f"anthropic installed; it will load after QGIS restarts ({type(e).__name__})")
        else:
            fail(f"anthropic was installed but does not import: {e!r}")


def check_samples(repo):
    d = os.path.join(repo, "data", "samples")
    missing = [f for f in SAMPLE_FILES if not os.path.isfile(os.path.join(d, f))]
    if not missing:
        ok(f"sample data in {d}")
        return True
    for f in missing:
        warn(f"missing {os.path.join(d, f)}")
    warn("Download hcd-sample-data-syracuse.zip from the repository's Releases page "
         f"and unzip its files into {d}")
    return False


def run_env_check(repo):
    path = os.path.join(repo, "scripts", "qgis_env_check.py")
    ns = {"__name__": "hcd_env_check", "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), ns)
    rep = ns["run"](write=True)
    if rep.get("written_to"):
        ok("environment report saved: {}".format(rep["written_to"]))
    blocked = [m for m, v in rep["modules"].items()
               if not v["ok"] and "Application Control" in v.get("error", "")]
    if blocked:
        fail("Windows Smart App Control (or an IT policy) blocked {}. HCD cannot work "
             "until it is allowed: Windows Security > App & browser control > Smart App "
             "Control settings > Off, then restart the computer and run this again. On "
             "a computer managed by IT, ask them to allow QGIS.".format(", ".join(blocked)))
    if rep.get("required_missing"):
        warn("environment check: missing {}".format(", ".join(rep["required_missing"])))
    else:
        ok("environment check: everything HCD needs imports in this QGIS")


def main():
    del _report[:]
    print("=" * 72)
    print("Healthy Community Designer - setup")
    print("=" * 72)
    try:
        check_qgis()
        repo = find_repo()
        ok(f"code folder: {repo}")
        install_packages()
        link_plugin(repo)
        samples = check_samples(repo)
        run_env_check(repo)
    except SetupError:
        _finish(False)
        return
    except Exception as e:
        import traceback
        traceback.print_exc()
        _say("XX", f"unexpected error: {e!r}")
        _finish(False)
        return
    _finish(True, samples)


def _finish(success, samples=True):
    if success:
        head = "Setup finished." if samples else "Setup finished, but the sample data is missing."
        tail = ("Now quit QGIS completely and open it again. Then open "
                "Plugins > Healthy Community Designer.")
    else:
        head = "Setup stopped."
        tail = ("Fix the line marked [XX] and run this again. If you are stuck, send the "
                "text from this console to Gary.")
    print("-" * 72)
    print(head)
    print(tail)
    try:
        from qgis.PyQt.QtWidgets import QMessageBox
        box = QMessageBox.information if success else QMessageBox.warning
        box(None, "Healthy Community Designer setup",
            head + "\n\n" + "\n".join(_report) + "\n\n" + tail)
    except Exception:
        pass


main()
