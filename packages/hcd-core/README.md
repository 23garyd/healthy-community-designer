# hcd-core

Headless Python library: data acquisition, analysis, scoring, optimisation, geometry
synthesis, validation. **No QGIS import, ever** — see
[decision 0001](../../docs/decisions/0001-headless-core.md).

```
hcd_core/
  models/study_area.py     StudyArea + configured pilot sites, resolve_study_area()
  data/base.py             DataProvider ABC (cache + fail-visibly), LayerResult
  data/cache.py            on-disk versioned cache (GeoParquet, pickle fallback)
  data/provenance.py       Provenance record carried by every layer
  data/http.py             arcgis_query (paginated), overpass (3 mirrors)
  data/providers/          parcels, buildings, osm (ped network), parks, acs
  describe.py              describe_community → CommunityProfile
  agent/                   design assistant (decision 0014): DesignWorkspace (deterministic
                           edits + gate), ToolRunner (Claude tools), DesignAgent (tool loop)
```

Tests are fully offline (`tests/conftest.py` blocks real HTTP).
