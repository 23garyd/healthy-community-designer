import json
import sys
from pathlib import Path

import geopandas as gpd
import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "hcd-core" / "tests"))
from conftest import _no_network, cache  # noqa: F401
from test_describe import providers

from hcd_cli import main as M


def test_areas(capsys):
    assert M.main(["areas"]) == 0
    assert "springfield_ma" in capsys.readouterr().out


def test_unknown_place(capsys):
    assert M.main(["describe", "Hanover, NH"]) == 2
    assert "no configured study area" in capsys.readouterr().err


@pytest.mark.parametrize("fail,code", [((), 0), (("parks",), 1)])
def test_describe_end_to_end(tmp_path, cache, monkeypatch, capsys, fail, code):  # noqa: F811
    monkeypatch.setattr(M, "default_providers", lambda c, use_cache: providers(cache, fail))
    j, g = tmp_path / "p.json", tmp_path / "p.gpkg"
    assert M.main(["describe", "Springfield, MA", "--json", str(j), "--gpkg", str(g)]) == code
    out = capsys.readouterr().out
    assert "Springfield, MA — North End" in out and "provenance" in out
    prof = json.loads(j.read_text(encoding="utf-8"))
    assert prof["study_area"]["key"] == "springfield_ma"
    assert len(gpd.read_file(g, layer="parcels")) == 2
    if fail:
        assert "GAPS" in out
