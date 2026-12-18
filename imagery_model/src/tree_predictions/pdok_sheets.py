"""Download the PDOK orthophoto sheets over an area and list them as a local
imagery catalog for ``bulk_predict plan --imagery``.

Beeldmateriaal Nederland publishes each year's national orthophoto
(Het Waterschapshuis; PDOK, CC BY 4.0) as 4 km x 4 km sheets in RD New
(EPSG:28992), named by their north-west corner, at 25 cm: an RGB and a CIR
(near infrared, red, green) GeoTIFF each, JPEG-compressed in 256 px tiles.
The models were trained on red, green, blue and near infrared, so each sheet
becomes one 4-band VRT: the RGB sheet's three bands and the CIR sheet's first.
``point_predict.LocalCatalog`` reads the catalog; the sheets are resampled to
the model's 30 cm grid on read, bilinearly, as the training raster was.

The sheet date is the flight's: the store has no per-sheet date, so pass the
block's (``--date``); Amsterdam's block 9/2 was flown on 2025-05-13
(the exposure centres the training acquisition recorded).

    uv run --group imagery python -m tree_predictions.pdok_sheets \\
      --area bulk_areas/nlams-5km.geojson --out artifacts/imagery/pdok2025-ams
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import urllib.request
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

SHEET_M = 4000
SHEET_PIXELS = 16000
RESOLUTION_M = 0.25
EPSG = 28992
DEFAULT_BASE = "https://fsn1.your-objectstorage.com/hwh-ortho/{year}/Ortho/{block}"
ATTRIBUTION = "Beeldmateriaal Nederland / Het Waterschapshuis; PDOK, CC BY 4.0"


def sheet_name(year: int, west: int, north: int, kind: str) -> str:
    return f"{year}_{west:06d}_{north:06d}_{kind}_lrl.tif"


#: The sheet grid's origin: corners fall at 2 km past a multiple of 4 km
#: (2025_110000_490000 spans 110-114 km east, 486-490 km north).
SHEET_ORIGIN_M = 2000


def sheets_meeting(bounds: tuple[float, float, float, float]) -> list[tuple[int, int]]:
    """(west, north) of every 4 km sheet the RD box (west, south, east, north) meets."""
    west, south, east, north = (v - SHEET_ORIGIN_M for v in bounds)
    x0, x1 = math.floor(west / SHEET_M), math.ceil(east / SHEET_M)
    y0, y1 = math.floor(south / SHEET_M), math.ceil(north / SHEET_M)
    return [(x * SHEET_M + SHEET_ORIGIN_M, (y + 1) * SHEET_M + SHEET_ORIGIN_M)
            for x in range(x0, x1) for y in range(y0, y1)]


def area_in_rd(path: Path):
    from pyproj import Transformer
    from shapely.geometry import shape
    from shapely.ops import transform, unary_union

    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("type") == "FeatureCollection":
        geometry = unary_union([shape(f["geometry"]) for f in payload["features"]])
    elif payload.get("type") == "Feature":
        geometry = shape(payload["geometry"])
    else:
        geometry = shape(payload)
    to_rd = Transformer.from_crs("EPSG:4326", f"EPSG:{EPSG}", always_xy=True).transform
    return transform(to_rd, geometry)


def sheet_vrt(rgb: str, cir: str, west: int, north: int) -> str:
    """One sheet's 4-band VRT: R, G, B from the RGB sheet, NIR = CIR band 1."""
    bands = [("Red", rgb, 1), ("Green", rgb, 2), ("Blue", rgb, 3), ("Undefined", cir, 1)]
    head = (f'<VRTDataset rasterXSize="{SHEET_PIXELS}" rasterYSize="{SHEET_PIXELS}">\n'
            f"<SRS>EPSG:{EPSG}</SRS>\n"
            f"<GeoTransform>{west}, {RESOLUTION_M}, 0, {north}, 0, -{RESOLUTION_M}</GeoTransform>\n")
    return head + "\n".join(
        f'<VRTRasterBand dataType="Byte" band="{n}"><ColorInterp>{interp}</ColorInterp>'
        f'<SimpleSource><SourceFilename relativeToVRT="1">{escape(name)}</SourceFilename>'
        f"<SourceBand>{band}</SourceBand>"
        f'<SrcRect xOff="0" yOff="0" xSize="{SHEET_PIXELS}" ySize="{SHEET_PIXELS}" />'
        f'<DstRect xOff="0" yOff="0" xSize="{SHEET_PIXELS}" ySize="{SHEET_PIXELS}" /></SimpleSource>'
        "</VRTRasterBand>"
        for n, (interp, name, band) in enumerate(bands, 1)
    ) + "\n</VRTDataset>\n"


def download(url: str, target: Path) -> bool:
    """Fetch *url* to *target* unless it is already there whole; False on 404."""
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            size = int(response.headers["Content-Length"])
    except urllib.error.HTTPError as error:
        if error.code in (403, 404):
            return False
        raise
    if target.exists() and target.stat().st_size == size:
        return True
    partial = target.with_suffix(".part")
    with urllib.request.urlopen(url, timeout=120) as response, partial.open("wb") as out:
        while chunk := response.read(1 << 20):
            out.write(chunk)
    if partial.stat().st_size != size:
        raise OSError(f"{url}: got {partial.stat().st_size} of {size} bytes")
    partial.replace(target)
    return True


def build(args: argparse.Namespace) -> int:
    from shapely.geometry import box

    area = area_in_rd(Path(args.area))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    base = args.base.format(year=args.year, block=args.block)
    items: list[dict[str, Any]] = []
    sheets = [s for s in sheets_meeting(area.bounds)
              if box(s[0], s[1] - SHEET_M, s[0] + SHEET_M, s[1]).intersects(area)]
    print(f"{len(sheets)} sheets meet the area", file=sys.stderr)
    for k, (west, north) in enumerate(sheets, 1):
        names = {kind: sheet_name(args.year, west, north, kind) for kind in ("RGB", "CIR")}
        found = all(
            download(f"{base}/beelden_{kind}_tif_tegels/{name}", out / name) for kind, name in names.items()
        )
        if not found:
            print(f"[{k}/{len(sheets)}] {west},{north}: not published", file=sys.stderr)
            continue
        vrt = out / f"{args.year}_{west:06d}_{north:06d}.vrt"
        vrt.write_text(sheet_vrt(names["RGB"], names["CIR"], west, north), encoding="utf-8")
        items.append({"id": vrt.stem, "href": vrt.name, "datetime": args.date,
                      "bbox": [west, north - SHEET_M, west + SHEET_M, north]})
        print(f"[{k}/{len(sheets)}] {vrt.stem}", file=sys.stderr)
    catalog = {"collection": "pdok", "epsg": EPSG, "year": args.year, "resolution_m": RESOLUTION_M,
               "attribution": ATTRIBUTION,
               "source": base, "items": items}
    (out / "catalog.json").write_text(json.dumps(catalog, indent=1) + "\n", encoding="utf-8")
    print(f"{len(items)} sheets listed in {out / 'catalog.json'}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--area", required=True, help="GeoJSON (lon/lat) of the ground to cover")
    parser.add_argument("--out", required=True)
    parser.add_argument("--year", type=int, default=2025)
    parser.add_argument("--block", default="9/2", help="the store's flight block path (default 9/2, Amsterdam's)")
    parser.add_argument("--date", default="2025-05-13", help="the flight date the sheets are stamped with")
    parser.add_argument("--base", default=DEFAULT_BASE)
    return build(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
