"""Imagery that is not NAIP: a local catalog of national orthophoto sheets
(PDOK's for the Netherlands), read through the same paths as STAC items."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from tree_predictions import bulk_predict, pdok_sheets, point_predict
from tree_predictions.point_predict import LOCAL_CATALOG_PREFIX

EPSG = 28992
# A sheet 4 km on a side in RD New, central Amsterdam's (2025_118000_490000).
WEST, NORTH = 118_000, 490_000


def _sheet(tmp_path, *, value=90, pixels=400, resolution=10.0):
    """A 4-band sheet over (WEST, NORTH), coarse so the test stays small."""
    import rasterio
    from rasterio.transform import from_origin

    path = tmp_path / "sheet.tif"
    with rasterio.open(path, "w", driver="GTiff", width=pixels, height=pixels, count=4, dtype="uint8",
                       crs=f"EPSG:{EPSG}", transform=from_origin(WEST, NORTH, resolution, resolution)) as ds:
        ds.write(np.full((4, pixels, pixels), value, dtype="uint8"))
    return path


def _catalog(tmp_path, href, *, date="2025-05-13"):
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({"collection": "pdok", "epsg": EPSG, "items": [
        {"id": "2025_118000_490000", "href": href, "datetime": date,
         "bbox": [WEST, NORTH - 4000, WEST + 4000, NORTH]}]}))
    point_predict.local_catalog.cache_clear()
    return LOCAL_CATALOG_PREFIX + str(path)


def _rd_to_lonlat(x, y):
    from pyproj import Transformer

    return Transformer.from_crs(f"EPSG:{EPSG}", "EPSG:4326", always_xy=True).transform(x, y)


def test_a_local_catalog_answers_point_box_and_year_searches(tmp_path):
    url = _catalog(tmp_path, str(_sheet(tmp_path)))
    lon, lat = _rd_to_lonlat(WEST + 2000, NORTH - 2000)
    (item,) = point_predict.search_items(lat, lon, None, url)
    assert item.id == "2025_118000_490000" and item.properties["proj:epsg"] == EPSG
    assert item.datetime.year == 2025
    assert point_predict.search_items(lat, lon, 2025, url) == [item]
    with pytest.raises(SystemExit):
        point_predict.search_items(lat, lon, 2024, url)
    far_lon, far_lat = _rd_to_lonlat(WEST + 9000, NORTH - 2000)
    with pytest.raises(SystemExit):
        point_predict.search_items(far_lat, far_lon, None, url)
    bounds = {"west": lon - 0.001, "east": lon + 0.001, "south": lat - 0.001, "north": lat + 0.001}
    assert point_predict.year_items(bounds, 2025, url) == [item]
    assert point_predict.imagery_collection(url) == "pdok"
    assert point_predict.imagery_collection("https://planetarycomputer.microsoft.com/api/stac/v1") == "naip"


def test_a_relative_href_is_relative_to_the_catalog(tmp_path):
    _sheet(tmp_path)
    url = _catalog(tmp_path, "sheet.tif")
    (item, _), = point_predict.local_catalog(url).items
    assert item.assets["image"].href == str((tmp_path / "sheet.tif").resolve())


def test_a_local_tile_reads_the_sheet_on_its_own_grid_and_is_not_cached(tmp_path):
    url = _catalog(tmp_path, str(_sheet(tmp_path)))
    predictor = SimpleNamespace(chip_pixels=8, resolution_m=0.3, bands=[1, 2, 3, 4])
    lon, lat = _rd_to_lonlat(WEST + 1000, NORTH - 1000)
    tile = point_predict.load_tile(predictor, lat, lon, artifacts=tmp_path, year=None, stac_url=url,
                                   epsg_hint=EPSG)
    assert tile.crs == f"EPSG:{EPSG}" and tile.chip_id.startswith(f"p{EPSG}_")
    assert tile.valid_fraction == 1.0 and (tile.image == 90).all()
    assert tile.manifest["collection"] == "pdok" and tile.manifest["year"] == "2025"
    assert tile.manifest["sources"] == [{"item_id": "2025_118000_490000",
                                         "acquisition_datetime": "2025-05-13T00:00:00+00:00"}]
    assert tile.cache_dir.name == "pdok2025"
    assert not list((tmp_path / "point-tiles").rglob("*.tif"))  # the sheet is the cache
    # A neighbour comes from the sheet too, and is not written either.
    image = point_predict.neighbour_tile(tile.cache_dir, crs=tile.crs, west=tile.west + 2.4, north=tile.north,
                                         pixels=8, resolution_m=0.3, bands=[1, 2, 3, 4], stac_url=url)
    assert (image == 90).all()
    assert not list((tmp_path / "point-tiles").rglob("*"))


def test_a_pdok_imagery_version_mints_p_ids():
    from tree_predictions.tile_bundle_export import imagery_version

    version = imagery_version({"collection": "pdok", "year": "2025", "sources": [{"item_id": "2025_118000_490000"}]})
    assert version.startswith("pdok2025-")
    assert bulk_predict.imagery_code(version) == "p25"


def test_a_pdok_cohort_is_the_citys_cohort(tmp_path):
    """v7 evaluated Amsterdam as validation-nlams-pdok-2025; a NAIP-only
    pattern missed it and predicted with another city's config."""
    from tree_predictions.point_predict import city_cohort

    names = ["validation", "validation-nlams-pdok-2025", "validation-nlams-pdok-2025-review-796640a23af1",
             "validation-usbos"]
    cohorts = [tmp_path / name / "evaluation-metadata.json" for name in names]
    assert city_cohort(cohorts, "NLAMS").parent.name == "validation-nlams-pdok-2025"


def test_pdok_sheets_are_on_a_grid_offset_two_kilometres():
    # Published names: 2025_110000_490000 spans 110-114 km east, 486-490 km north.
    assert pdok_sheets.sheets_meeting((111_000, 487_000, 113_000, 489_000)) == [(110_000, 490_000)]
    assert sorted(pdok_sheets.sheets_meeting((113_900, 489_900, 114_100, 490_100))) == [
        (110_000, 490_000), (110_000, 494_000), (114_000, 490_000), (114_000, 494_000)]
    assert pdok_sheets.sheet_name(2025, 110_000, 490_000, "CIR") == "2025_110000_490000_CIR_lrl.tif"


def test_a_pdok_sheet_vrt_is_rgb_then_the_cir_near_infrared(tmp_path):
    import rasterio
    from rasterio.transform import from_origin

    for kind, values in (("RGB", (10, 20, 30)), ("CIR", (40, 50, 60))):
        with rasterio.open(tmp_path / f"{kind}.tif", "w", driver="GTiff", width=16000, height=16000, count=3,
                           dtype="uint8", crs=f"EPSG:{EPSG}", transform=from_origin(WEST, NORTH, 0.25, 0.25),
                           tiled=True, compress="deflate", sparse_ok=True) as ds:
            for band, value in enumerate(values, 1):
                ds.write(np.full((256, 256), value, dtype="uint8"), band,
                         window=rasterio.windows.Window(0, 0, 256, 256))
    vrt = tmp_path / "sheet.vrt"
    vrt.write_text(pdok_sheets.sheet_vrt("RGB.tif", "CIR.tif", WEST, NORTH))
    with rasterio.open(vrt) as ds:
        assert ds.count == 4 and ds.crs.to_epsg() == EPSG
        assert ds.transform == from_origin(WEST, NORTH, 0.25, 0.25)
        assert ds.read(window=rasterio.windows.Window(0, 0, 1, 1))[:, 0, 0].tolist() == [10, 20, 30, 40]


@pytest.mark.parametrize("alpha", [True, False])
def test_local_block_border_matches_full_tile_warp(tmp_path, monkeypatch, alpha):
    import rasterio

    path = _sheet(tmp_path, pixels=400, resolution=10)
    data = np.random.default_rng(5).integers(0, 256, (4, 400, 400), dtype=np.uint8)
    with rasterio.open(path, "r+") as ds:
        color = rasterio.enums.ColorInterp
        fourth = color.alpha if alpha else color.undefined
        ds.colorinterp = (color.red, color.green, color.blue, fourth)
        ds.write(data)
    url = _catalog(tmp_path, str(path))
    (item, _), = point_predict.local_catalog(url).items
    options = dict(crs=f"EPSG:{EPSG}", pixels=32, resolution_m=12, bands=[1, 2, 3, 4])
    west, north = WEST + 1000.3, NORTH - 1000.7

    def full(c, r):
        return point_predict.read_tile(
            [item], west=west + 384 * c, north=north - 384 * r, **options,
        )[0]

    # Recreate the original full 4 x 4 mosaic, then take its central crop.
    tiles = {(c, r): full(c, r) for r in range(-1, 3) for c in range(-1, 3)}
    expected = np.concatenate([
        np.concatenate([tiles[c, r] for c in range(-1, 3)], axis=2) for r in range(-1, 3)
    ], axis=1)[:, 28:100, 28:100]
    windows = []
    original = point_predict.read_tile

    def read(*args, **kwargs):
        windows.append(kwargs["window"])
        return original(*args, **kwargs)

    monkeypatch.setattr(point_predict, "read_tile", read)
    sheets = point_predict.LocalSheets()
    try:
        actual = point_predict.block_image(
            {(0, 0): tiles[0, 0]}, tmp_path / "pdok2025", west=west, north=north,
            tiles=2, margin=4, stac_url=url, sheets=sheets, **options,
        )
    finally:
        sheets.close()
    np.testing.assert_array_equal(actual, expected)
    assert actual.flags.owndata and actual.flags.c_contiguous
    assert windows.count(None) == 3
    areas = [w.width * w.height for w in windows if w is not None]
    assert areas.count(4 * 4) == 4 and areas.count(32 * 4) == 8


def test_local_sheet_readers_isolate_threads_and_close_after_shutdown(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    path = str(_sheet(tmp_path))
    sheets = point_predict.LocalSheets()

    def borrow():
        with sheets.open(path) as source:
            return source

    first = borrow()
    assert borrow() is first
    with ThreadPoolExecutor(max_workers=1) as pool:
        other = pool.submit(borrow).result()
        assert other is not first and not other.closed
        with sheets.open(path) as active:
            assert active is first
            sheets.close()
            assert other.closed and not active.closed
    assert first.closed
    assert borrow().closed  # a late prefetch cannot refill the cache


def test_local_sheet_readers_evict_and_discard_failed_reads(tmp_path):
    sheets = point_predict.LocalSheets()
    opened = []
    try:
        for i in range(sheets.PER_THREAD + 1):
            folder = tmp_path / str(i)
            folder.mkdir()
            path = str(_sheet(folder, pixels=8))
            with sheets.open(path) as source:
                opened.append(source)
        assert opened[0].closed and not any(src.closed for src in opened[1:])
        with pytest.raises(OSError), sheets.open(path) as source:
            assert source is opened[-1]
            raise OSError("failed read")
        assert source.closed
        with sheets.open(path) as reopened:
            assert reopened is not source
    finally:
        sheets.close()
    assert reopened.closed and all(src.closed for src in opened)


@pytest.mark.parametrize("step", [(1, 0), (0, -1)])
def test_adjacent_blocks_share_strips_and_corners(tmp_path, monkeypatch, step):
    import rasterio
    from pyproj import Transformer

    path = _sheet(tmp_path)
    with rasterio.open(path, "r+") as ds:
        color = rasterio.enums.ColorInterp
        ds.colorinterp = (color.red, color.green, color.blue, color.undefined)
        ds.write(np.random.default_rng(13).integers(0, 256, (4, 400, 400), dtype=np.uint8))
    url = _catalog(tmp_path, str(path))
    predictor = SimpleNamespace(chip_pixels=32, resolution_m=12, bands=[1, 2, 3, 4])
    transform = Transformer.from_crs(EPSG, 4326, always_xy=True)

    def fetch(dc, dr, sheets):
        wanted = {}
        for c in range(3):
            for r in range(3):
                lon, lat = transform.transform(
                    119040 + (3 * dc + c + 0.5) * 384, 488448 - (3 * dr + r + 0.5) * 384
                )
                wanted[c, r] = lat, lon
        return point_predict.fetch_block(
            predictor, wanted, tiles=3, margin=4, artifacts=tmp_path, year=2025,
            stac_url=url, city="NLAMS", envelopes={}, territory={}, epsg_hint=EPSG, sheets=sheets,
        )

    baseline = fetch(*step, None)
    reads = []
    original = point_predict.read_tile

    def read(*args, **kwargs):
        if kwargs.get("window") is not None:
            reads.append(kwargs["window"])
        return original(*args, **kwargs)

    monkeypatch.setattr(point_predict, "read_tile", read)
    sheets = point_predict.LocalSheets()
    try:
        fetch(0, 0, sheets)
        assert len(reads) == 16
        reads.clear()
        actual = fetch(*step, sheets)
        # Three side strips come from full tiles, the two corners from strips.
        assert len(reads) == 11
        np.testing.assert_array_equal(actual.image, baseline.image)
        for position, tile in actual.loaded.items():
            assert tile.manifest == baseline.loaded[position].manifest
            assert tile.valid_fraction == baseline.loaded[position].valid_fraction
    finally:
        sheets.close()


def test_border_reuse_needs_identical_sources_grid_and_bands():
    sheets = point_predict.LocalSheets()

    def key(west=1.0, bands=(1, 2), href="sheet.tif", name="a"):
        item = SimpleNamespace(id=name, assets={"image": SimpleNamespace(href=href)})
        return sheets.tile_key([item], "EPSG:28992", west, 2.0, 8, 0.3, bands)

    assert key() == key(bands=[1, 2])
    assert key() != key(west=np.nextafter(1.0, 2.0))
    assert key() != key(bands=(2, 1))
    assert key() != key(href="other.tif")
    assert key() != key(name="b")
    assert key(href="https://example.org/remote.tif") is None
    assert key(href="/vsicurl/remote.tif") is None


def test_border_cache_owns_only_strips_and_evicts_the_least_recently_used():
    from rasterio.windows import Window

    sheets = point_predict.LocalSheets()
    tile = np.arange(64, dtype=np.uint8).reshape(1, 8, 8)
    edge = Window(0, 6, 8, 2)
    sheets.BORDER_BYTES = 32  # two strips
    for key in ("a", "b"):
        sheets.remember_edges(key, [edge], tile)
    hit = sheets.cached_border("a", Window(6, 6, 2, 2), 8)
    assert not hit.flags.writeable and not np.shares_memory(tile, hit)
    np.testing.assert_array_equal(hit, tile[:, 6:, 6:])
    sheets.remember_edges("c", [edge], tile)
    assert sheets.cached_border("b", edge, 8) is None
    assert sheets.cached_border("a", edge, 8) is not None
    assert sheets.cached_border("a", Window(0, 0, 8, 2), 8) is None
    sheets.close()
    sheets.remember_edges("d", [edge], tile)
    assert sheets.cached_border("c", edge, 8) is None
    assert sheets.cached_border("d", edge, 8) is None
