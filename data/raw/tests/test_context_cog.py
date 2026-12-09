"""The context job's GeoTIFF reader samples like GDAL's nearest warp, offline."""
import io
from pathlib import Path
import sys

import numpy as np
import pytest
import tifffile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'context'))
from cog import read_nearest  # noqa: E402

NODATA = 9999
# Pixel centre of source pixel (0, 0); PixelIsPoint, as Landsat Collection 2 writes it,
# so GDAL puts the raster's corner half a pixel up and left: (599985, 4700015).
TIE_X, TIE_Y = 600000., 4700000.


class Response:
    def __init__(self, content, total):
        self.content, self.status_code = content, 206
        self.headers = {'Content-Range': f'bytes 0-{len(content)-1}/{total}'}

    def raise_for_status(self):
        pass


class RangeServer:
    """A session that answers Range requests from bytes, counting them."""

    def __init__(self, data):
        self.data, self.requests = data, 0

    def get(self, url, headers, timeout):
        self.requests += 1
        start, stop = map(int, headers['Range'].removeprefix('bytes=').split('-'))
        return Response(self.data[start:stop+1], len(self.data))


def geotiff(source, epsg=32619, pixel_is_point=True):
    keys = [1, 1, 0, 4,
            1024, 0, 1, 1,                               # projected model
            1025, 0, 1, 2 if pixel_is_point else 1,      # raster type
            3072, 0, 1, epsg,                            # projected CRS
            3076, 0, 1, 9001]                            # metres
    buffer = io.BytesIO()
    tifffile.imwrite(buffer, source, tile=(16, 16), compression='zlib', extratags=[
        (33550, 'd', 3, (30., 30., 0.), False),
        (33922, 'd', 6, (0., 0., 0., TIE_X, TIE_Y, 0.), False),
        (34735, 'H', len(keys), keys, False),
        (42113, 's', 0, str(NODATA), False),
    ])
    return buffer.getvalue()


@pytest.fixture
def source():
    values = np.arange(40*40, dtype='uint16').reshape(40, 40)
    values[20, 5] = NODATA
    return values


def test_grid_aligned_off_the_centres_takes_the_pixel_right_and_below(source):
    # Target corners on multiples of 30 put every target centre on a source
    # pixel edge; GDAL takes the pixel to the right and below.
    server = RangeServer(geotiff(source))
    left, top = 600000., 4700010. - 30*14
    got = read_nearest('https://x/a.tif', 'EPSG:32619', (30., 0., left, 0., -30., top), 10, 8,
                       nodata=0, http=server)
    rows = np.floor((4700015 - (top - 30*np.arange(8) - 15))/30).astype(int)
    cols = np.floor(((left + 30*np.arange(10) + 15) - 599985)/30).astype(int)
    expected = source[np.ix_(rows, cols)].copy()
    expected[expected == NODATA] = 0
    assert rows[0] == 14 and cols[0] == 1  # crosses a tile row and column boundary
    np.testing.assert_array_equal(got, expected)
    assert got.dtype == source.dtype
    assert (got == 0).sum() == 1  # the source's own nodata pixel


def test_outside_the_source_is_nodata(source):
    server = RangeServer(geotiff(source))
    got = read_nearest('https://x/a.tif', 'EPSG:32619', (30., 0., 599985. - 60, 0., -30., 4700015.), 4, 2,
                       nodata=0, http=server)
    np.testing.assert_array_equal(got, [[0, 0, 0, 1], [0, 0, 40, 41]])


def test_pixel_is_area_tiepoint_is_the_corner(source):
    server = RangeServer(geotiff(source, pixel_is_point=False))
    got = read_nearest('https://x/a.tif', 'EPSG:32619', (30., 0., TIE_X, 0., -30., TIE_Y), 2, 2,
                       nodata=0, http=server)
    np.testing.assert_array_equal(got, source[:2, :2])


def test_reads_only_the_tile_rows_it_needs():
    source = np.ones((160, 160), dtype='uint16')
    server = RangeServer(geotiff(source))
    read_nearest('https://x/a.tif', 'EPSG:32619', (30., 0., TIE_X, 0., -30., TIE_Y - 30*20), 3, 3,
                 nodata=0, http=server)
    # One header block plus one request for the single tile row the window touches.
    assert server.requests == 2


def test_other_projection_is_transformed(source):
    # A grid in the scene's neighbouring UTM zone lands on the same pixels.
    from pyproj import Transformer
    x, y = Transformer.from_crs(32619, 32618, always_xy=True).transform(599985 + 30*5.5, 4700015 - 30*7.5)
    got = read_nearest('https://x/a.tif', 'EPSG:32618', (1., 0., x - .5, 0., -1., y + .5), 1, 1,
                       nodata=0, http=RangeServer(geotiff(source)))
    assert got[0, 0] == source[7, 5]
