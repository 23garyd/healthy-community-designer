import geopandas as gpd
import pandas as pd
import pytest
from conftest import StaticProvider, local_gdf, sq

from hcd_core.data.providers import parcels as P


# Regression cases from spike 001 verification (decision 0004, backlog M1).
@pytest.mark.parametrize("owner", [
    "RIOS LAURA E ESTATE OF",
    "BROWN JASON D & MARINEUSA P",
    "GUAMAN CASTRO MARIA TRANSITO",
    "MUSARA USA LLC",
    "SMITH JOHN",
    "COMMUNITY HOLDINGS INC",
    None,
    "",
])
def test_private_owners(owner):
    assert P.is_public_owner(owner) is False


@pytest.mark.parametrize("owner", [
    "SPRINGFIELD CITY OF",
    "CITY OF SPRINGFIELD",
    "SYR HOUSING AUTHORITY",
    "PEOPLE OF THE STATE OF NY",
    "COMMONWEALTH OF MASSACHUSETTS",
    "SPRINGFIELD REDEVELOPMENT AUTHORITY",
    "UNITED STATES OF AMERICA",
    "Springfield Housing Auth.",
])
def test_public_owners(owner):
    assert P.is_public_owner(owner) is True


def test_use_codes_massgis():
    codes = pd.Series(["1010", "130", "013", "031", "3400", "9030", None, "106"])
    vacant, res = P.classify_use(codes, "massgis")
    assert vacant.tolist() == [False, True, False, False, False, False, False, True]
    assert res.tolist() == [True, False, True, True, False, False, False, True]


def test_use_codes_nys():
    codes = pd.Series(["210", "311", "411", "483", "963", "220.0"])
    vacant, res = P.classify_use(codes, "nys")
    assert vacant.tolist() == [False, True, False, False, False, False]
    assert res.tolist() == [True, False, True, True, False, True]


def _parcels():
    return local_gdf([
        # id, owner, code, land, bldg, total
        dict(LOC_ID="house", OWNER1="SMITH JOHN", USE_CODE="101", POLY_TYPE="FEE",
             LAND_VAL=20000, BLDG_VAL=5000, TOTAL_VAL=25000, FY=2026, geometry=sq(0, 0, 20)),
        dict(LOC_ID="sha_housing", OWNER1="SPRINGFIELD HOUSING AUTHORITY", USE_CODE="111",
             POLY_TYPE="FEE", LAND_VAL=1, BLDG_VAL=9, TOTAL_VAL=10, FY=2026,
             geometry=sq(30, 0, 30)),
        dict(LOC_ID="city_lot", OWNER1="SPRINGFIELD CITY OF", USE_CODE="9320",
             POLY_TYPE="FEE", LAND_VAL=5000, BLDG_VAL=0, TOTAL_VAL=5000, FY=2026,
             geometry=sq(70, 0, 30)),
        dict(LOC_ID="vacant_res", OWNER1="RIOS LAURA E ESTATE OF", USE_CODE="130",
             POLY_TYPE="FEE", LAND_VAL=3000, BLDG_VAL=0, TOTAL_VAL=3000, FY=2026,
             geometry=sq(110, 0, 20)),
        dict(LOC_ID="row", OWNER1="SPRINGFIELD CITY OF", USE_CODE="", POLY_TYPE="ROW",
             LAND_VAL=0, BLDG_VAL=0, TOTAL_VAL=0, FY=2026, geometry=sq(0, 30, 150, 10)),
        dict(LOC_ID="shed_house", OWNER1="DOE JANE", USE_CODE="101", POLY_TYPE="FEE",
             LAND_VAL=9000, BLDG_VAL=1000, TOTAL_VAL=10000, FY=2026, geometry=sq(0, 60, 20)),
        dict(LOC_ID="city_school", OWNER1="SPRINGFIELD CITY OF", USE_CODE="934",
             POLY_TYPE="FEE", LAND_VAL=1, BLDG_VAL=9, TOTAL_VAL=10, FY=2026,
             geometry=sq(150, 0, 30)),
        dict(LOC_ID="city_vacant", OWNER1="SPRINGFIELD CITY OF", USE_CODE="130",
             POLY_TYPE="FEE", LAND_VAL=5, BLDG_VAL=0, TOTAL_VAL=5, FY=2026,
             geometry=sq(190, 0, 30)),
    ])


def _parks():
    # an existing park covering the whole city_lot parcel
    return local_gdf([dict(source_id="osm/way/9", name="Lot Park", kind="park", source="osm",
                           is_baseline=True, geometry=sq(70, 0, 30))])


def _buildings():
    return local_gdf([
        dict(id="b_house", geometry=sq(5, 5, 10)),        # 100 m², all on "house"
        dict(id="b_sha", geometry=sq(35, 5, 15)),         # 225 m² on housing authority
        dict(id="b_shed", geometry=sq(62, 62, 5)),        # 25 m² — below 40 m² floor
        dict(id="b_straddle", geometry=sq(128, 5, 10)),   # 20% on vacant_res only
        dict(id="b_school", geometry=sq(155, 5, 20)),     # 400 m² on city_school
    ])


def _derive(buildings=True, parks=True):
    raw = P.normalize_massgis(_parcels())
    b = StaticProvider("buildings", _buildings(), use_cache=False) if buildings else None
    pk = StaticProvider("parks", _parks(), use_cache=False) if parks else None
    prov = P.ParcelsProvider(buildings=b, parks=pk, use_cache=False)
    from hcd_core.data.provenance import Provenance
    pv = Provenance("parcels", "t", "t", "t", "t", 3.0)
    from conftest import SA
    out = prov._derive(raw, SA, pv).set_index("parcel_id")
    return out, pv


def test_criterion4_flags():
    p, prov = _derive()
    assert p.loc["house", "is_occupied_housing"]
    assert p.loc["sha_housing", "owner_is_public"]
    assert p.loc["sha_housing", "is_occupied_housing"]          # housing-authority stock
    assert not p.loc["sha_housing", "is_acquirable"]            # …is housing
    assert p.loc["city_lot", "is_existing_park"]                 # already a park
    assert not p.loc["city_lot", "is_acquirable"]
    assert p.loc["city_school", "is_built"]                      # public but in use
    assert not p.loc["city_school", "is_acquirable"]
    assert not p.loc["city_school", "is_occupied_housing"]
    assert p.loc["city_vacant", "is_acquirable"]                 # public, unbuilt, not park
    assert not p.loc["vacant_res", "owner_is_public"]            # estate ≠ public
    assert p.loc["vacant_res", "is_acquirable"]                  # but vacant
    assert not p.loc["vacant_res", "is_occupied_housing"]        # straddling bldg <50%
    assert not p.loc["row", "is_acquirable"]                     # non-FEE
    assert not p.loc["shed_house", "is_occupied_housing"]        # shed < 40 m²
    # Low improvement ratio → review only, never acquirable (exclusion 2)
    assert p.loc["shed_house", "is_review_candidate"]
    assert not p.loc["house", "is_review_candidate"]            # occupied → excluded
    assert any("non-FEE" in n for n in prov.notes)


def test_housing_authority_code_is_residential():
    _, res = P.classify_use(pd.Series(["970"]), "massgis")
    assert res.iloc[0]


def test_unknown_parks_fails_closed():
    p, prov = _derive(parks=False)
    coded = p["is_open_space_coded"]
    assert p.loc[coded, "is_existing_park"].all()          # known from the use code alone
    assert p.loc[~coded, "is_existing_park"].isna().all()  # otherwise unknown
    assert not p["is_acquirable"].any()
    assert any("existing parks UNKNOWN" in n for n in prov.notes)


def test_unknown_occupancy_fails_closed():
    p, prov = _derive(buildings=False)
    # unknown where it could be housing; definitely not housing where it isn't coded so
    maybe = p["is_residential"] & ~p["is_vacant"]
    assert p.loc[maybe, "is_occupied_housing"].isna().all()
    assert not p.loc[~maybe, "is_occupied_housing"].any()
    assert not p["is_acquirable"].any()
    assert any("UNKNOWN" in n for n in prov.notes)


def test_nys_derives_building_value():
    g = gpd.GeoDataFrame({"TOTAL_AV": [100, None], "LAND_AV": [40, 10],
                          "PROP_CLASS": [210, 311]}, geometry=[None, None])
    n = P.normalize_nys(g)
    assert n["bldg_val"].iloc[0] == 60
    assert pd.isna(n["bldg_val"].iloc[1])                         # no total → unknown
    assert n["is_fee_parcel"].all()


@pytest.mark.parametrize("code,owner,backend,expected", [
    ("932", "SPRINGFIELD CITY OF", "massgis", True),       # conservation land
    ("9320", "SPRINGFIELD CITY OF", "massgis", True),
    ("934", "SPRINGFIELD CITY OF", "massgis", False),      # education
    ("330", "City Of Syr Parks-Burnet", "nys", True),      # parks-dept owner
    ("963", "City Of Syracuse", "nys", True),              # municipal park
    ("311", "City Of Syracuse TD", "nys", False),          # tax-delinquent vacant
    ("311", "PARKSIDE HOLDINGS", "nys", False),            # not a word match
])
def test_open_space(code, owner, backend, expected):
    got = P.is_open_space(pd.Series([code]), pd.Series([owner]), backend)
    assert bool(got.iloc[0]) is expected


def test_land_bank_and_agencies_are_public():
    from hcd_core.data.providers.parcels import is_public_owner

    for o in ("GSPDC", "Greater Syracuse Property Development Corp", "Syr Urban Renewal Agency",
              "Onond County Industi Dev Agen", "New York State"):
        assert is_public_owner(o), o
    for o in ("Syracuse University", "Erie Blvd Assoc LLC", "Home Headquarters, Inc.",
              "HSBC Bank, USA, N.A."):
        assert not is_public_owner(o), o
