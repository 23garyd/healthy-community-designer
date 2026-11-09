"""Where the plugin finds the Claude API key (decision 0014).

Order:
  1. ``ANTHROPIC_API_KEY`` in the environment (Settings ▸ Options ▸ System ▸ Environment);
  2. a key saved from the assistant page, kept in **QGIS's encrypted authentication
     database** (protected by the QGIS master password). QGIS settings only hold the id
     of that entry, never the key.

The key never goes into the repo, a project file, or the session log.
"""
from __future__ import annotations

import os

from qgis.core import QgsApplication, QgsAuthMethodConfig, QgsSettings

SETTING = "hcd/assistant/authcfg"
CONFIG_NAME = "Healthy Community Designer — Claude API key"


def _auth():
    return QgsApplication.authManager()


def stored_authcfg() -> str:
    return str(QgsSettings().value(SETTING, "") or "")


def _unlock() -> bool:
    """Ask for the master password if needed (QGIS shows its own dialog)."""
    am = _auth()
    if am.isDisabled():
        return False
    return am.masterPasswordIsSet() or am.setMasterPassword(True)


def stored_key() -> str | None:
    cid = stored_authcfg()
    if not cid or not _unlock():
        return None
    cfg = QgsAuthMethodConfig()
    if not _auth().loadAuthenticationConfig(cid, cfg, True):
        return None
    return cfg.config("password") or None


def api_key() -> tuple[str | None, str]:
    """→ (key, where it came from: 'environment', 'QGIS auth database' or '')."""
    k = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if k:
        return k, "environment"
    k = stored_key()
    return (k, "QGIS auth database") if k else (None, "")


def save_key(key: str) -> bool:
    key = key.strip()
    if not key or not _unlock():
        return False
    am = _auth()
    cfg = QgsAuthMethodConfig("Basic")
    cfg.setName(CONFIG_NAME)
    cfg.setConfig("username", "anthropic")
    cfg.setConfig("password", key)
    cid = stored_authcfg()
    if cid and cid in am.configIds():
        cfg.setId(cid)
        ok = am.updateAuthenticationConfig(cfg)
    else:
        ok = am.storeAuthenticationConfig(cfg)
        ok = ok[0] if isinstance(ok, tuple) else ok
    if ok and cfg.id():
        QgsSettings().setValue(SETTING, cfg.id())
    return bool(ok and cfg.id())


def forget_key() -> None:
    cid = stored_authcfg()
    if cid and _unlock() and cid in _auth().configIds():
        _auth().removeAuthenticationConfig(cid)
    QgsSettings().remove(SETTING)
