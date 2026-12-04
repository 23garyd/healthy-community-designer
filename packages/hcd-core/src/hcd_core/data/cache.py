"""On-disk, versioned cache for provider results.

Keyed by provider name + provider version + study-area fingerprint + params. Bumping a
provider's ``version`` invalidates its entries without touching anyone else's.
Layers are stored as GeoParquet (tables as Parquet) next to a JSON sidecar holding the
provenance, so a cache hit returns the same provenance the original fetch recorded.
If pyarrow is missing (not verified as bundled with QGIS — see backlog) the cache falls
back to pickle, which round-trips dtypes exactly; cache files are local and never shared.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import geopandas as gpd
import pandas as pd

from hcd_core.data.provenance import Provenance

DEFAULT_ROOT = Path(os.environ.get("HCD_CACHE_DIR", Path.home() / ".cache" / "hcd"))


class DiskCache:
    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root else DEFAULT_ROOT

    def key(self, provider: str, version: str, fingerprint: str, params: dict) -> str:
        blob = json.dumps(params, sort_keys=True, default=str)
        h = hashlib.sha1(f"{provider}|{version}|{fingerprint}|{blob}".encode()).hexdigest()[:16]
        return f"{provider}__v{version}__{h}"

    def _meta_path(self, key: str) -> Path:
        return self.root / key.split("__", 1)[0] / f"{key}.json"

    def get(self, key: str) -> tuple[pd.DataFrame, Provenance] | None:
        meta_p = self._meta_path(key)
        if not meta_p.exists():
            return None
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        data_p = meta_p.with_name(meta["file"])
        if not data_p.exists():
            return None
        if meta["format"] == "parquet":
            df = gpd.read_parquet(data_p) if meta["geo"] else pd.read_parquet(data_p)
        else:
            df = pd.read_pickle(data_p)
        prov = Provenance.from_dict(meta["provenance"])
        prov.from_cache = True
        return df, prov

    def put(self, key: str, df: pd.DataFrame, prov: Provenance) -> None:
        meta_p = self._meta_path(key)
        meta_p.parent.mkdir(parents=True, exist_ok=True)
        try:
            import pyarrow  # noqa: F401

            fmt, ext = "parquet", ".parquet"
        except ImportError:
            fmt, ext = "pickle", ".pkl"
        data_p = meta_p.with_suffix(ext)
        tmp = data_p.with_suffix(ext + ".tmp")
        if fmt == "parquet":
            df.to_parquet(tmp)
        else:
            df.to_pickle(tmp)
        tmp.replace(data_p)
        meta = {"format": fmt, "file": data_p.name, "geo": isinstance(df, gpd.GeoDataFrame),
                "provenance": prov.to_dict()}
        meta_p.write_text(json.dumps(meta, indent=1, default=str), encoding="utf-8")
