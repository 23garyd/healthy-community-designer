# hcd-cli

Headless command line over `hcd-core`. M1 exit criterion: a data profile of the pilot
community from a place name.

```bash
pip install -e "packages/hcd-core[overture,dev]" -e packages/hcd-cli
set -a; source .env; set +a            # CENSUS_API_KEY
hcd areas
hcd describe "Springfield, MA" --json out/springfield.json --gpkg out/springfield.gpkg
```

Exit code is 0 when every layer loaded, 1 when the profile has gaps, 2 for an unknown
place. Results are cached under `$HCD_CACHE_DIR` (default `~/.cache/hcd`); `--no-cache`
refetches.
