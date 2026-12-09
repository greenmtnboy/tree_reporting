"""Read one band of a remote tiled GeoTIFF onto a target grid, nearest neighbour.

Pure Python (tifffile for the header, HTTP range requests for the tiles, pyproj
for the projection), so the job needs no GDAL and no system libraries: a
GDAL-based wheel links the worker's libexpat, which the slim image lacks.

Matches what GDAL's WarpedVRT with nearest resampling returns: a target pixel
takes the source pixel its centre falls in, a centre on a source pixel edge
takes the pixel to its right and below, and a centre outside the source is
`nodata`. A PixelIsPoint raster's tiepoint is a pixel centre, so its corner is
half a pixel up and left, as GDAL reads it. A source pixel equal to the file's
own nodata value comes back as `nodata`.

Across projections the pixel centres are transformed exactly, where GDAL
interpolates (an error budget of an eighth of a pixel), so about 1-2% of
pixels along source pixel edges differ from GDAL's; on the source's own grid
the two are identical. Boston's grid is its scenes' UTM zone.
"""
import io

import numpy as np
from pyproj import CRS, Transformer
import requests
from requests.adapters import HTTPAdapter
import tifffile
from urllib3.util.retry import Retry

HEADER_BYTES = 1 << 16
USER_AGENT = 'arborary.world city environmental context'
PIXEL_IS_POINT = 2


def session():
    s = requests.Session()
    s.headers['User-Agent'] = USER_AGENT
    s.mount('https://', HTTPAdapter(max_retries=Retry(total=4, backoff_factor=2,
            status_forcelist=[429, 500, 502, 503, 504])))
    return s


class RangeFile(io.RawIOBase):
    """A seekable read-only file over HTTP range requests, for tifffile's header parse."""

    def __init__(self, url, http):
        self.url, self.http, self.pos, self.blocks = url, http, 0, {}
        first = self._get(0, HEADER_BYTES)
        self.blocks[0] = first
        self.size = int(self.last_response.headers['Content-Range'].rsplit('/', 1)[1])

    def _get(self, start, length):
        r = self.http.get(self.url, headers={'Range': f'bytes={start}-{start+length-1}'}, timeout=(20, 180))
        r.raise_for_status()
        if r.status_code != 206:
            raise ValueError(f'Server ignored the range request ({r.status_code}): {self.url.split("?")[0]}')
        self.last_response = r
        return r.content

    def read_range(self, start, length):
        data = self._get(start, length)
        if len(data) != length:
            raise ValueError(f'Short range read: {len(data)} of {length} bytes')
        return data

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        self.pos = {io.SEEK_SET: 0, io.SEEK_CUR: self.pos, io.SEEK_END: self.size}[whence] + offset
        return self.pos

    def readinto(self, buffer):
        n = min(len(buffer), max(self.size - self.pos, 0))
        out, pos = bytearray(), self.pos
        while len(out) < n:  # whole 64 KiB blocks, so the tag arrays cost a few requests
            block = pos // HEADER_BYTES
            if block not in self.blocks:
                start = block*HEADER_BYTES
                self.blocks[block] = self.read_range(start, min(HEADER_BYTES, self.size - start))
            data = self.blocks[block]
            skip = pos - block*HEADER_BYTES
            out += data[skip:skip + n - len(out)]
            pos = block*HEADER_BYTES + len(data)
        buffer[:n] = out
        self.pos += n
        return n


def georeference(tif):
    """(epsg, left, top, xres, yres) of the full-resolution image, as GDAL reads it."""
    geo = tif.geotiff_metadata
    if not geo or 'ModelPixelScale' not in geo or 'ModelTiepoint' not in geo:
        raise ValueError('GeoTIFF lacks a pixel scale and tiepoint')
    epsg = int(geo.get('ProjectedCSTypeGeoKey') or geo['GeographicTypeGeoKey'])
    xres, yres = geo['ModelPixelScale'][:2]
    i, j, _, x, y, _ = geo['ModelTiepoint'][:6]
    left, top = x - i*xres, y + j*yres
    if int(geo.get('GTRasterTypeGeoKey', 1)) == PIXEL_IS_POINT:
        left, top = left - xres/2, top + yres/2
    return epsg, left, top, xres, yres


def read_nearest(url, crs, transform, width, height, nodata=0, http=None):
    """Band 1 of `url` on the grid `transform` (a, b, c, d, e, f; north up) of width x height."""
    a, b, c, d, e, f = transform
    if b or d:
        raise ValueError('Rotated target grids are not supported')
    http = http or session()
    with RangeFile(url, http) as handle, tifffile.TiffFile(handle) as tif:
        page = tif.pages.first
        if not page.is_tiled or page.samplesperpixel != 1:
            raise ValueError('Expected a tiled single-band GeoTIFF')
        epsg, left, top, xres, yres = georeference(tif)
        xs = c + a*(np.arange(width) + .5)
        ys = f + e*(np.arange(height) + .5)
        gx, gy = np.meshgrid(xs, ys)
        if CRS.from_user_input(crs) != CRS.from_epsg(epsg):
            gx, gy = Transformer.from_crs(crs, epsg, always_xy=True).transform(gx, gy)
        cols = np.floor((gx - left)/xres).astype('int64')
        rows = np.floor((top - gy)/yres).astype('int64')
        src_h, src_w = page.shape[:2]
        inside = (cols >= 0) & (cols < src_w) & (rows >= 0) & (rows < src_h)
        out = np.full((height, width), nodata, dtype=page.dtype)
        if not inside.any():
            return out
        tl, tw = page.tilelength, page.tilewidth
        r0, r1 = rows[inside].min(), rows[inside].max() + 1
        c0, c1 = cols[inside].min(), cols[inside].max() + 1
        tr0, tr1, tc0, tc1 = r0//tl, (r1 - 1)//tl + 1, c0//tw, (c1 - 1)//tw + 1
        window = np.empty(((tr1 - tr0)*tl, (tc1 - tc0)*tw), dtype=page.dtype)
        across = -(-src_w // tw)
        offsets, counts = page.dataoffsets, page.databytecounts
        decode = page.decode
        for tr in range(tr0, tr1):
            # One request per tile row: a COG stores a row's tiles back to back.
            index = [tr*across + tc for tc in range(tc0, tc1)]
            stored = [i for i in index if counts[i]]
            start = min((offsets[i] for i in stored), default=0)
            stop = max((offsets[i] + counts[i] for i in stored), default=0)
            data = handle.read_range(start, stop - start) if stored else b''
            for tc, i in zip(range(tc0, tc1), index):
                chunk = data[offsets[i] - start:offsets[i] - start + counts[i]] if counts[i] else None
                tile, _, _ = decode(chunk, i)
                if tile is None:  # a sparse tile: nothing stored
                    tile = np.full((tl, tw), page.nodata or 0, dtype=page.dtype)
                window[(tr - tr0)*tl:(tr - tr0 + 1)*tl, (tc - tc0)*tw:(tc - tc0 + 1)*tw] = \
                    tile.reshape(tl, tw)
        values = window[rows[inside] - tr0*tl, cols[inside] - tc0*tw]
        if page.nodata is not None:  # the source's own nodata reads as ours, as GDAL's warp does
            values[values == page.nodata] = nodata
        out[inside] = values
        return out
