"""The staged national registers: the copy round-trips, and only its job reads the portal."""

from __future__ import annotations

import ast
import io
import json
import re
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq
import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = RAW_DIR.parent
STAGING_DIR = DATA_DIR / "register_staging"
sys.path[:0] = [str(RAW_DIR), str(STAGING_DIR)]

import portals  # noqa: E402
from shared import anf, inpa, nrhp, rce, registers  # noqa: E402
from shared.ingest import UpstreamUnavailable  # noqa: E402
from shared.platforms.arcgis import iter_features  # noqa: E402

# What names a staged register's portal in a URL or a layer address.
PORTAL_ADDRESSES = (
    "nrhp_locations/MapServer",
    "service.pdok.nl/rce/",
    "service.pdok.nl/kadaster/bestuurlijkegebieden",
    "features.geoportail.lu",
    "data.public.lu/api/",
    "download.data.public.lu",
    "mercator.vlaanderen.be",
    "opendata.maps.vic.gov.au",
    "POP/merimee",
    "Pinellas_County_Tree_Inventory/FeatureServer",
    "Tree_Inventory_Map1/FeatureServer",
    "ags3.scgov.net/server/rest/services/Hosted/TreeInventory",
)


def stage(monkeypatch, register: str, layers, edited_at=lambda _: None) -> None:
    """Serve *layers* as the staged *register*."""
    buffer = io.BytesIO()
    pq.write_table(registers.register_table(layers, edited_at), buffer)
    registers._column.cache_clear()
    parquet = pq.ParquetFile(buffer)

    def staged_file(name):
        assert name == register
        return parquet

    monkeypatch.setattr(registers, "_staged_file", staged_file)


@pytest.fixture(autouse=True)
def fresh_columns():
    yield
    registers._column.cache_clear()


def listing(ref, x, y, edited=0, **attributes):
    return {
        "attributes": {
            "OBJECTID": 1, "NRIS_Refnum": ref, "RESNAME": f"House {ref}", "ResType": "building", "Address": "1 Main St",
            "City": "Bend", "County": "Deschutes", "State": "OREGON", "CertDate": "19800101", "STATUS": "Listed",
            "EDIT_DATE": edited, **attributes,
        },
        "geometry": {"x": x, "y": y},
    }


def stage_listings(monkeypatch, points, polygons=()):
    empty = {"attributes": listing("0", 0, 0)["attributes"], "geometry": None}
    stage(
        monkeypatch, "nrhp", [("0", points), ("1", list(polygons) or [empty])],
        lambda f: portals.esri_ms_to_datetime(f["attributes"]["EDIT_DATE"]),
    )


def test_a_box_reads_the_features_it_meets_in_the_portals_order(monkeypatch):
    square = {"type": "Polygon", "coordinates": [[[4, 52], [5, 52], [5, 53], [4, 53], [4, 52]]]}
    features = [
        {"id": "inside", "geometry": {"type": "Point", "coordinates": [4.9, 52.4]}},
        {"id": "outside", "geometry": {"type": "Point", "coordinates": [6.5, 53.2]}},
        {"id": "crossing", "geometry": square},
        {"id": "nowhere", "geometry": None},
    ]
    stage(monkeypatch, "rce", [("a", features), ("b", [{"id": "other", "geometry": square}])])
    found = registers.staged_features("rce", "a", (52.3, 52.5, 4.8, 5.1))
    assert found == [features[0], features[2]]
    assert registers.staged_features("rce", "a") == features
    with pytest.raises(RuntimeError, match="no layer 'c'"):
        registers.staged_features("rce", "c")


def test_a_layer_with_no_features_is_not_published():
    with pytest.raises(RuntimeError, match="returned no features"):
        registers.register_table([("a", [])], lambda _: None)


def test_a_missing_point_has_no_envelope():
    assert registers.envelope({"x": "NaN", "y": "NaN"}) == (None,) * 4
    assert registers.envelope({"rings": [[[1, 2], [3, 5], [0, 4], [1, 2]]]}) == (0, 2, 3, 5)


def test_a_register_not_staged_yet_is_unavailable_not_broken(monkeypatch):
    registers._staged_file.cache_clear()
    monkeypatch.setattr(registers, "staging_modified_at", lambda name: datetime.fromtimestamp(0, tz=timezone.utc))
    with pytest.raises(UpstreamUnavailable, match="register-nrhp"):
        registers.staged_features("nrhp", "0")


def test_a_city_watermark_ignores_an_edit_elsewhere(monkeypatch):
    stage_listings(monkeypatch, [listing("1", -121.3, 44.05, edited=86_400_000), listing("2", -80, 30, edited=9e11)])
    assert nrhp.national_register_modified_at("USBND", "Bend") == datetime(1970, 1, 2, tzinfo=timezone.utc)


def test_the_national_register_reads_as_the_server_answered(monkeypatch):
    stage_listings(
        monkeypatch,
        [listing("1", -121.3, 44.05), listing("2", -121.3, 44.05, City="Redmond"), listing("3", -80, 30)],
    )
    assert nrhp.national_register("USBND", "Bend", "bnd")["landmark_id"] == ["bnd-nr-1"]


def test_a_staged_layer_answers_the_wheres_the_cities_use(monkeypatch):
    stage_listings(monkeypatch, [listing("1", -121.3, 44.05), listing("2", -80, 30, State="FLORIDA", County="Pinellas")])

    def refs(**query):
        pages = iter_features(nrhp.NRHP_LAYERS[0], out_fields="NRIS_Refnum", **query)
        return [f["attributes"]["NRIS_Refnum"] for page in pages for f in page]

    assert refs() == ["1", "2"]
    assert refs(where="County = 'Pinellas' AND State = 'FLORIDA'") == ["2"]
    assert refs(where="State = 'MARYLAND'") == []
    assert refs(extra_params=nrhp.bounds_query("USBND")) == ["1"]
    for query in ({"where": "CertDate > 5"}, {"out_sr": 3857}, {"extra_params": {"time": "1"}}):
        with pytest.raises(ValueError):
            refs(**query)


def test_every_field_a_city_asks_for_is_staged():
    staged = set(nrhp.STAGED_FIELDS.split(","))
    for path in RAW_DIR.glob("us*/*_landmarks*.py"):
        for fields in re.findall(r'"(OBJECTID,(?:NRIS_Refnum|EDIT_DATE)[^"]*)"', path.read_text(encoding="utf-8")):
            assert set(fields.split(",")) <= staged, path.name


def test_a_read_over_the_paging_limit_is_split(monkeypatch):
    points = {str(i): 50.0 + i / 100 for i in range(400)}

    def inside(bbox):
        south, _, north, *_ = bbox.split(",")
        return [k for k, lat in points.items() if float(south) <= lat <= float(north)]

    monkeypatch.setattr(portals, "MAX_START", 150)
    monkeypatch.setattr(portals, "_hits", lambda url, layer, bbox: len(inside(bbox)))
    monkeypatch.setattr(
        portals, "_pdok_page",
        lambda url, layer, count, startIndex, sortBy, bbox: [{"id": k} for k in inside(bbox)][startIndex:startIndex + count],
    )
    assert set(portals.rce_box("points", (50.0, 3.0, 54.0, 7.5))) == set(points)


def test_a_geoportal_read_cut_short_raises(monkeypatch):
    monkeypatch.setattr(
        portals, "get_json_with_retry", lambda url, params, timeout: {"features": [{}], "numberMatched": 2, "links": []}
    )
    with pytest.raises(RuntimeError, match="1 of 2"):
        portals.geoportal_features("709/0")


def test_the_catalogue_stamp_is_the_newest_dataset(monkeypatch):
    stamps = iter(["2026-12-12T16:05:14+00:00", "2026-11-26T02:02:30+00:00"])
    monkeypatch.setattr(portals, "get_json_with_retry", lambda url, timeout: {"last_update": next(stamps)})
    assert portals.udata_updated(portals.INPA_DATASETS) == datetime(2026, 12, 12, 16, 5, 14, tzinfo=timezone.utc)


def catalogue(monkeypatch, files: dict[str, dict]) -> list[str]:
    """Serve *files* (address -> payload) and, for any catalogue entry, two uploads and a link."""
    asked = []

    def get(url, params=None, timeout=None):
        asked.append(url)
        if url in files:
            return files[url]
        assert url.startswith(portals.UDATA), url
        name = url.rstrip("/").rsplit("/", 1)[1]
        return {"last_update": "2026-12-21T01:03:47+00:00", "resources": [
            {"format": "pygeoapi", "url": "https://elsewhere/api", "last_modified": "2026-12-21T00:00:00+00:00"},
            {"format": "geojson", "url": f"https://files/{name}/old", "last_modified": "2025-01-01T00:00:00+00:00"},
            {"format": "geojson", "url": f"https://files/{name}/new", "last_modified": "2026-12-12T16:05:12+00:00"},
        ]}

    monkeypatch.setattr(portals, "get_json_with_retry", get)
    return asked


def test_luxembourgs_trees_are_read_from_the_newest_files_and_not_the_geoportal(monkeypatch):
    trees = {name: {"type": "Feature", "properties": {"n": name},
                    "geometry": {"type": "Point", "coordinates": [6.2, 49.8]}} for name in anf.LAYERS}
    asked = catalogue(monkeypatch, {f"https://files/{n}/new": {"features": [f]} for n, f in trees.items()})
    table = portals.anf_rows()
    uploaded = datetime(2026, 12, 12, 16, 5, 12)
    assert [(r["layer"], r["edited_at"]) for r in table.to_pylist()] == [(name, uploaded) for name in anf.LAYERS]
    assert portals.anf_updated() == uploaded.replace(tzinfo=timezone.utc)
    assert not any("geoportail" in url for url in asked)

    stage(monkeypatch, "anf", [(name, [f]) for name, f in trees.items()], lambda _: uploaded.replace(tzinfo=timezone.utc))
    assert anf.features(anf.REMARKABLE, (49.7, 49.9, 6.1, 6.3)) == [trees[anf.REMARKABLE]]
    assert anf.modified_at() == uploaded.replace(tzinfo=timezone.utc)


def test_a_catalogue_entry_that_lost_its_file_raises(monkeypatch):
    monkeypatch.setattr(portals, "get_json_with_retry", lambda url, timeout: {"resources": [{"format": "shp.zip"}]})
    with pytest.raises(RuntimeError, match="no dated GeoJSON"):
        portals.anf_updated()


def test_addresses_are_staged_in_the_geoportals_order_and_do_not_date_the_register(monkeypatch):
    houses = [{"properties": {"id_geoportail": i}, "geometry": {"type": "Point", "coordinates": [6.1, 49.6]}}
              for i in ("058F2", "029C1")]
    catalogue(monkeypatch, {f"https://files/{inpa.ADDRESSES}/new": {"features": houses}})
    monkeypatch.setattr(portals, "geoportal_features", lambda collection: [{"properties": {"name": collection}}])
    rows = portals.geoportail_rows().to_pylist()
    assert [r["feature"] for r in rows if r["layer"] == inpa.ADDRESSES] == [
        json.dumps(h, separators=(",", ":")) for h in reversed(houses)]
    stamps = {r["layer"]: r["edited_at"] for r in rows}
    assert stamps == {"709/0": datetime(2026, 12, 21, 1, 3, 47), "709/1": datetime(2026, 12, 21, 1, 3, 47),
                      inpa.ADDRESSES: None}


def test_every_register_has_a_model_and_a_job_before_the_landmark_lane():
    jobs = {j["key"]: j for j in tomllib.loads((DATA_DIR / "trilogy.toml").read_text(encoding="utf-8"))["cloud"]["job"]}
    assert {p.name for p in STAGING_DIR.glob("*_register.preql")} == {f"{n}_register.preql" for n in portals.PORTALS}
    for name in portals.PORTALS:
        model = (STAGING_DIR / f"{name}_register.preql").read_text(encoding="utf-8")
        assert f"#rows`('{name}')" in model and f"#updated`('{name}')" in model
        assert f"staging/{registers.object_name(name)}`:`gcs://" in model
        job = jobs[f"register-{name}"]
        assert job["entrypoint"] == f"register_staging/{name}_register.preql"
        assert job["schedule"].endswith("* * SAT")


def _strings(path: Path) -> list[str]:
    """The string literals a script uses; its docstrings are not among them."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    prose = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    return [
        n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in prose
    ]


# Not a register, and no city reads it: one hand-fired staging job
# (lidar-segments-lulux) downloads this file, and its readers use the copy.
STAGED_ELSEWHERE = {"shared/canopy.py": "https://download.data.public.lu/resources/lidar-2024-arbres/"}


def test_no_city_reads_a_staged_registers_portal():
    """Hundreds of jobs a week asked these servers for one rectangle each; now
    one does.  A city that needs more of a register adds it to portals.py."""
    offenders = []
    for path in RAW_DIR.rglob("*"):
        if path.suffix not in (".py", ".preql") or {"tests", "tools"} & set(path.relative_to(RAW_DIR).parts):
            continue
        text = path.read_text(encoding="utf-8")
        if not any(address in text for address in PORTAL_ADDRESSES):
            continue
        used = _strings(path) if path.suffix == ".py" else re.sub(r"(?m)#[^`'\n]*$", "", text).splitlines()
        own = STAGED_ELSEWHERE.get(path.relative_to(RAW_DIR).as_posix())
        used = [s for s in used if not (own and s.startswith(own))]
        offenders += [f"{path.relative_to(RAW_DIR)}: {a}" for a in PORTAL_ADDRESSES if any(a in s for s in used)]
    assert not offenders, "read the staged copy (shared/registers.py) instead:\n  " + "\n  ".join(offenders)


def test_a_dutch_city_is_cut_from_the_staged_municipality(monkeypatch):
    square = {"type": "Polygon", "coordinates": [[[5, 51], [6, 51], [6, 52], [5, 52], [5, 51]]]}

    def monument(number, name, lon):
        return {
            "properties": {
                "namespace": rce.RCE_NAMESPACE, "text": name, "versionid": "2026-12-01T11:48:34Z",
                "ciCitation": f"https://monumentenregister.cultureelerfgoed.nl/monumenten/{number}",
            },
            "geometry": {"type": "Point", "coordinates": [lon, 51.45]},
        }

    polygons, points = rce.RCE_LAYERS
    stage(
        monkeypatch, "rce",
        [
            (polygons, [{"properties": {}, "geometry": None}]),
            (points, [monument(1, "Evoluon", 5.45), monument(2, "Elders", 5.0 - 1)]),
            (rce.MUNICIPALITIES, [{"properties": {"identificatie": "GM0772"}, "geometry": square}]),
        ],
        lambda f: portals.iso_utc((f.get("properties") or {}).get("versionid")),
    )
    assert rce.rijksmonumenten_table("NLEIN", "GM0772", "eindhoven")["name"].to_pylist() == ["Evoluon"]
    assert rce.rijksmonumenten_modified_at("NLEIN") == datetime(2026, 12, 1, 11, 48, 34, tzinfo=timezone.utc)
    with pytest.raises(RuntimeError, match="no boundary for GM9999"):
        rce.municipality_polygons("GM9999")
    with pytest.raises(RuntimeError, match="no register feature"):
        rce.rijksmonumenten_modified_at("NLGRQ")
