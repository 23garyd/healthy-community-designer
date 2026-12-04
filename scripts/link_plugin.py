# Healthy Community Designer - link a code checkout into QGIS, for developers
# (decisions 0017, 0018). Testers install the release ZIP instead.
#
# Run it INSIDE QGIS, on Windows or macOS:
#   Plugins > Python Console > Show Editor > Open Script... > this file > Run Script.
#
# It links packages/hcd-qgis/hcd_qgis into your QGIS profile (a directory junction on
# Windows - no administrator rights needed - a symlink elsewhere), turns the plugin on,
# and checks the sample data in data/samples. The plugin then runs hcd_core from this
# checkout; the Python packages QGIS lacks come from the plugin's own first-run setup
# window (hcd_qgis/deps.py). Safe to run again. Restart QGIS afterwards.
#
# Plain ASCII on purpose: QGIS's console editor reads scripts with the system code page.
# ruff: noqa: BLE001, S110

import os
import sys
import time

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


def main():
    del _report[:]
    print("=" * 72)
    print("Healthy Community Designer - link the code checkout into QGIS")
    print("=" * 72)
    try:
        repo = find_repo()
        ok(f"code folder: {repo}")
        link_plugin(repo)
        samples = check_samples(repo)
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
        head = "Linked." if samples else "Linked, but the sample data is missing."
        tail = ("Quit QGIS and open it again, then Plugins > Healthy Community Designer. "
                "The first time, its setup window installs any Python packages QGIS lacks.")
    else:
        head = "Stopped."
        tail = "Fix the line marked [XX] and run this again."
    print("-" * 72)
    print(head)
    print(tail)
    try:
        from qgis.PyQt.QtWidgets import QMessageBox
        box = QMessageBox.information if success else QMessageBox.warning
        box(None, "Healthy Community Designer", head + "\n\n" + "\n".join(_report)
            + "\n\n" + tail)
    except Exception:
        pass


main()
