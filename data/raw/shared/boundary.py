"""A city's real boundary, for a territory a rectangle cannot draw.

`CITY_TERRITORY` in `shared/ingest.py` is rectangles, which is enough for
neighbours a river separates.  It is not enough for towns that interlock
street by street (Cambridge and Somerville, Brookline inside Boston): a
staircase of rectangles fine enough to follow them is hundreds of boxes,
slower to test and still a few metres wrong.  Nor for a city alone on the
map, whose rectangle takes in its suburbs' OSM trees.  A city with a file in
`data/raw/boundaries/` is its polygon instead:

    boundaries/{code}.json   one Feature, a Polygon or MultiPolygon in
                                WGS84 (longitude, latitude), with where it
                                came from in its properties

Dropping a file there is the registration.  `shared.ingest` reads the
polygon for `in_city_territory`, carves it out of any rectangle city whose
box it sits in, and the OSM extract keeps only the nodes inside it.
`tools/fetch_boundary.py` downloads one from the US Census.

**The files never reach a worker.**  Every polygon is a few tens of kilobytes
and the cloud sync caps its body, so the directory is excluded from the
bundle (`[cloud] exclude` in trilogy.toml).  `tools/publish_boundaries.py`
uploads them as one parquet per country, each named by its files' content
hash, and writes `BOUNDARY_PARQUETS` below; a worker, which has no
`boundaries/` directory, reads those, and a checkout reads the files.  The
hash keeps the two the same: `test_the_published_boundaries_are_the_files`
fails until the files are republished.

**A worker downloads the polygon it asks about, not the world's.**  Every
ingest and probe is its own process, so whatever one reads is read hundreds
of times a day.  Which cities have a boundary is answered from
`BOUNDARY_PARQUETS` with no read (`boundary_codes`, `has_boundary`), a
polygon's envelope is the city's `CITY_TERRITORY` entry, and a polygon is two
ranged requests: its country's footer (`FOOTER_BYTES`), then the city's own
row group.

No dependency beyond the standard library (pyarrow only on a worker, to read
the parquet): this is imported by every ingest,
and the predicted ingest asks it about millions of rows, so `contains` reads
only the edges that cross the point's latitude band.
"""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import time
import urllib.request
from functools import lru_cache
from pathlib import Path

BOUNDARY_DIR = Path(__file__).resolve().parents[1] / "boundaries"

BOUNDARY_PUBLIC_PREFIX = "https://storage.googleapis.com/trilogy_public_models/duckdb/trees/reference"

# Country (the first two letters of a city code) to its parquet and the cities
# in it, each a row group.  Written by tools/publish_boundaries.py --publish;
# do not edit by hand.
# publish_boundaries:begin
BOUNDARY_PARQUETS: dict[str, tuple[str, str]] = {
    "BE": (
        "boundaries_be_a01b983c7637.parquet",
        "BEAAR BEANR BEBKZ BEBRS BEEDE BEHEM BEKAP BEKON BEMOR BESCT BESTB BEWIJ BEWOM",
    ),
    "BR": (
        "boundaries_br_ff647dba1944.parquet",
        "BRNIT BRVIX",
    ),
    "CL": (
        "boundaries_cl_f6ab5c9a8f37.parquet",
        "CLNUN CLVIT",
    ),
    "CO": (
        "boundaries_co_1787e151518f.parquet",
        "COBGA COIBE COPEI COSAB",
    ),
    "DE": (
        "boundaries_de_d118d5d6c689.parquet",
        "DEALP DEBDH DEBER DECGN DEDIN DEDTM DEDUI DEEMM DEFRA DEHAM DEHMK DEHUX DEISS DEKEV "
        "DEKLE DEKLF DEKRE DELEJ DEMOE DEMST DENKV DENOR DERHB DEROS DESCB DESOB DESWT DEVIE "
        "DEVOE DEWES DEWUE DEXAN",
    ),
    "FR": (
        "boundaries_fr_b15ca3323a6e.parquet",
        "FRBES FRBOD FRGNB FRLYO FRMPL FRNTE FRPAR FRRNS FRSXB FRTLS",
    ),
    "HK": (
        "boundaries_hk_66f0863e5215.parquet",
        "HKHKG",
    ),
    "IL": (
        "boundaries_il_b6fdea146373.parquet",
        "ILHOD ILTLV",
    ),
    "IN": (
        "boundaries_in_f45ae843573e.parquet",
        "INBLR INPNQ",
    ),
    "KR": (
        "boundaries_kr_7baf7d49abad.parquet",
        "KRDAE KRGOY KRGUR KRGWC KRHNM KRNYJ KRSEL KRUJB",
    ),
    "LU": (
        "boundaries_lu_af137d3cffd7.parquet",
        "LUBAU LUBCH LUBDF LUBEE LUBET LUBIW LUBKE LUBRE LUBSN LUBTF LUBUS LUBUU LUBZF LUCEL "
        "LUCNS LUCOL LUCTN LUDDE LUDIE LUDIP LUDLM LUDUD LUECH LUEDE LUESS LUETT LUEZD LUEZT "
        "LUFEE LUFLS LUFLW LUFRS LUFSB LUGAR LUGRB LUGSD LUGVC LUHAB LUHEL LUHES LUHFN LUJEU "
        "LUJGG LUKAY LUKHL LUKII LUKOP LUKRH LUKRJ LULDL LULEL LULIN LULNG LULUX LULWR LUMBS "
        "LUMDC LUMME LUMRT LUMRZ LUMTN LUNAN LUNOU LUPRH LUPRZ LUPTN LUPTT LURBH LURDN LUREI "
        "LUREM LURKM LUROE LURSP LURUM LUSAN LUSBD LUSCH LUSCR LUSEL LUSFG LUSKK LUSSG LUSTE "
        "LUSTG LUSTN LUSWL LUTDL LUTRO LUUSL LUVIA LUVIC LUWEI LUWET LUWIL LUWLB LUWLF LUWLG "
        "LUWNG LUWNS",
    ),
    "MY": (
        "boundaries_my_a5eb3387f8a0.parquet",
        "MYIPU MYJHB",
    ),
    "NL": (
        "boundaries_nl_85a7bd29b3f1.parquet",
        "NLAAC NLAAH NLAAM NLABL NLACK NLAER NLALK NLALM NLALT NLAME NLAML NLAMS NLAMV NLAPE "
        "NLAPN NLARN NLASS NLAST NLAWD NLBAA NLBAR NLBCK NLBEE NLBEL NLBEQ NLBER NLBEV NLBEY "
        "NLBGN NLBLA NLBLL NLBMD NLBNN NLBNS NLBOO NLBOR NLBRD NLBRE NLBRM NLBRN NLBRR NLBRW "
        "NLBRX NLBSL NLBST NLBUK NLBUN NLBUR NLBXT NLBZM NLCAS NLCOE NLCPI NLCRK NLCUB NLDAL "
        "NLDAN NLDBI NLDEU NLDEV NLDFM NLDHR NLDIJ NLDIM NLDLF NLDOE NLDOI NLDON NLDOR NLDRE "
        "NLDRM NLDRO NLDRU NLDUI NLEDE NLEEM NLEES NLEEZ NLEIJ NLEIN NLELB NLEMM NLENK NLENS "
        "NLEPE NLERM NLESU NLETT NLEVO NLGBA NLGEN NLGIZ NLGOE NLGOF NLGOI NLGOM NLGOO NLGOR "
        "NLGOU NLGRQ NLGTB NLGUL NLHAA NLHAG NLHAR NLHBG NLHDB NLHDE NLHEL NLHEN NLHES NLHEZ "
        "NLHGL NLHIA NLHIL NLHKE NLHKH NLHKN NLHLM NLHLO NLHMS NLHOE NLHOG NLHOU NLHOV NLHRD "
        "NLHRL NLHRN NLHRV NLHSA NLHTB NLHTM NLHTW NLHUI NLHUL NLHUM NLHVK NLHVS NLHXG NLIJI "
        "NLIKL NLKAA NLKAI NLKAM NLKER NLKLL NLKOL NLKPL NLKRI NLKWK NLLAA NLLAF NLLAM NLLAN "
        "NLLAR NLLCH NLLDD NLLDL NLLEU NLLEY NLLID NLLIR NLLOS NLLOZ NLLPK NLLSG NLLSV NLLTE "
        "NLLWR NLMAA NLMDD NLMDF NLMDL NLMDM NLMDR NLMEI NLMEP NLMGW NLMID NLMNT NLMOE NLMOL "
        "NLMOO NLMRN NLMSL NLMST NLMTL NLNBN NLNBW NLNIJ NLNKK NLNOA NLNOO NLNOP NLNOQ NLNOV "
        "NLNRW NLNUE NLNUN NLNWG NLNWK NLOAT NLOBK NLODW NLOGE NLOIH NLOIW NLOLB NLOLZ NLOMD "
        "NLOMM NLOOL NLOOS NLOPT NLOSS NLOSZ NLOUD NLOUT NLOVE NLOWI NLPAP NLPEE NLPEK NLPIN "
        "NLPTN NLPUM NLQCT NLQDG NLQDS NLRCP NLRDM NLREW NLRHD NLRHE NLRID NLRIH NLRNK NLROE "
        "NLROO NLRTM NLRVE NLRWD NLRYS NLRZD NLSBC NLSBR NLSCH NLSCI NLSEW NLSIG NLSIM NLSIN "
        "NLSLD NLSLS NLSML NLSMO NLSOE NLSOM NLSRP NLSTE NLSTH NLSTI NLSTK NLSUD NLSVT NLSWD "
        "NLTBB NLTEX NLTEY NLTHO NLTIE NLTLB NLTNO NLTNZ NLTSL NLTWT NLTYT NLUIT NLURK NLUTC "
        "NLUTG NLUTR NLVAL NLVDH NLVDL NLVDM NLVEE NLVEL NLVEN NLVER NLVGT NLVIJ NLVLA NLVLI "
        "NLVLK NLVLL NLVLS NLVNR NLVOO NLVOS NLVRS NLWAA NLWAD NLWBD NLWCH NLWDB NLWDH NLWES "
        "NLWET NLWEV NLWGW NLWID NLWIM NLWLK NLWMW NLWOD NLWOE NLWOM NLWOR NLWRT NLWSB NLWSS "
        "NLWST NLWSW NLWTL NLWTV NLWTW NLZBQ NLZDP NLZDV NLZEV NLZEW NLZIT NLZLB NLZOU NLZST "
        "NLZTM NLZUD NLZUT NLZWA NLZWI NLZWO",
    ),
    "SG": (
        "boundaries_sg_08aeeb2e59ea.parquet",
        "SGSIN",
    ),
    "US": (
        "boundaries_us_9669648bc6bd.parquet",
        "USAAC USACO USALX USANP USARC USARL USATH USATL USAUR USAUS USBAK USBAL USBCO USBEB "
        "USBEL USBEV USBFS USBIR USBIS USBKL USBKV USBLB USBLT USBND USBNV USBOI USBOS USBOU "
        "USBOW USBRA USBRK USBRL USBRS USBSH USBTR USBTV USBVD USBVH USBVN USBWD USBWH USBZN "
        "USCAM USCAN USCCF USCCH USCCT USCCW USCHE USCHH USCHT USCHV USCHY USCLF USCLM USCLT "
        "USCLW USCMD USCMO USCMR USCNL USCOL USCPB USCPK USCRS USCTC USCUP USCVL USDAN USDED "
        "USDEN USDHT USDLY USDUN USDUR USDVN USEBR USEDM USEHB USELN USEPA USESC USEUG USEVE "
        "USEVN USFCH USFFX USFHT USFMH USFMT USFRX USFSD USFTC USFXC USGBT USGEC USGEG USGIL "
        "USGJT USGLD USGPK USGTB USGUL USHBH USHIN USHLB USHMB USHOU USHRN USHUL USHWC USHYT "
        "USIES USIND USKNC USKNS USLAH USLAL USLAN USLAR USLAS USLAX USLGT USLKS USLOU USLRL "
        "USLSV USLVH USLVL USLYF USLYN USLYT USMAD USMBH USMCI USMDR USMED USMES USMGC USMGH "
        "USMHD USMIL USMLB USMLD USMNP USMPT USMRN USMRS USMSD USMSN USMSO USMSR USMTR USMTV "
        "USMVL USMYV USNAH USNAP USNBW USNCC USNCR USNEE USNOL USNPT USNPV USNRB USNVT USNWT "
        "USNYC USOAK USOKP USOLD USONT USOPK USOSW USOXR USPAO USPAS USPCF USPEA USPGC USPHL "
        "USPIE USPIN USPIT USPLF USPLN USPLV USPOR USPSL USPTV USPVD USPWM USQCY USRAL USRDL "
        "USRDN USRDS USREV USRIC USRKV USROC USROS USRVP USRWC USSAC USSAF USSAL USSAN USSAU "
        "USSBR USSCL USSCR USSEA USSEM USSFO USSGE USSJC USSLM USSLP USSLT USSMO USSMQ USSMS "
        "USSMT USSNA USSNV USSOM USSOU USSPB USSPE USSPF USSPL USSRF USSRQ USSRS USSRT USSSF "
        "USSTO USSWA USSYR USTEM USTIB USTKP USTPS USTRE USUAR USUMB USUPK USVEN USVNA USVNC "
        "USWAS USWAT USWDS USWEL USWEY USWGV USWHO USWLT USWNC USWNT USWTV USZAC",
    ),
}
# publish_boundaries:end

# The first request for a country asks for this much of the file's end, which
# must hold its footer (`publish_boundaries.py` refuses one that outgrows it).
FOOTER_BYTES = 96 * 1024

Ring = list[tuple[float, float]]  # (longitude, latitude), closed
Edge = tuple[float, float, float, float]  # lon0, lat0, lon1, lat1


class Boundary:
    """One city's polygon: even-odd over every ring, so a hole is outside."""

    def __init__(self, rings: list[Ring]):
        if not rings or any(len(ring) < 4 or ring[0] != ring[-1] for ring in rings):
            raise ValueError("a boundary needs closed rings of at least three corners")
        self.rings = rings
        lons = [lon for ring in rings for lon, _ in ring]
        lats = [lat for ring in rings for _, lat in ring]
        self.lat_min, self.lat_max = min(lats), max(lats)
        self.lon_min, self.lon_max = min(lons), max(lons)
        edges = [
            (a[0], a[1], b[0], b[1])
            for ring in rings
            for a, b in zip(ring, ring[1:])
            if a[1] != b[1]  # a level edge crosses no scanline
        ]
        # About one edge per band on average; each band lists the edges whose
        # latitude span reaches into it.
        self._band_count = max(1, len(edges))
        self._band_height = (self.lat_max - self.lat_min) / self._band_count or 1.0
        self._bands: list[list[Edge]] = [[] for _ in range(self._band_count)]
        for edge in edges:
            low, high = sorted((edge[1], edge[3]))
            for band in range(self._band_of(low), self._band_of(high) + 1):
                self._bands[band].append(edge)

    def _band_of(self, latitude: float) -> int:
        return min(self._band_count - 1, max(0, int((latitude - self.lat_min) / self._band_height)))

    @property
    def box(self) -> tuple[float, float, float, float]:
        """(lat_min, lat_max, lon_min, lon_max), the order CITY_BOUNDS uses."""
        return (self.lat_min, self.lat_max, self.lon_min, self.lon_max)

    def contains(self, latitude: float, longitude: float) -> bool:
        """Whether the point is inside.  A point on an edge two polygons share
        belongs to exactly one of them (the crossing test is half-open)."""
        if not (self.lat_min <= latitude <= self.lat_max and self.lon_min <= longitude <= self.lon_max):
            return False
        inside = False
        for lon0, lat0, lon1, lat1 in self._bands[self._band_of(latitude)]:
            if (lat0 <= latitude) != (lat1 <= latitude) and longitude < lon0 + (latitude - lat0) * (
                lon1 - lon0
            ) / (lat1 - lat0):
                inside = not inside
        return inside

    def wkt(self) -> str:
        """The polygon as WKT, the text `geo_from_text` reads."""

        def ring_text(ring: Ring) -> str:
            return "(" + ", ".join(f"{lon:.6f} {lat:.6f}" for lon, lat in ring) + ")"

        polygons = _polygons(self.rings)
        if len(polygons) == 1:
            return "POLYGON(" + ", ".join(ring_text(r) for r in polygons[0]) + ")"
        return "MULTIPOLYGON(" + ", ".join("(" + ", ".join(ring_text(r) for r in p) + ")" for p in polygons) + ")"


def _signed_area(ring: Ring) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:])) / 2


def _polygons(rings: list[Ring]) -> list[list[Ring]]:
    """Rings grouped as GeoJSON orders them: an exterior (counter-clockwise),
    then its holes (clockwise)."""
    polygons: list[list[Ring]] = []
    for ring in rings:
        if _signed_area(ring) > 0 or not polygons:
            polygons.append([ring])
        else:
            polygons[-1].append(ring)
    return polygons


def rings_of(geometry: dict) -> list[Ring]:
    """Every ring of a GeoJSON Polygon or MultiPolygon, exterior first and
    wound the GeoJSON way so `_polygons` can regroup them."""
    kind = geometry.get("type")
    if kind == "Polygon":
        polygons = [geometry["coordinates"]]
    elif kind == "MultiPolygon":
        polygons = geometry["coordinates"]
    else:
        raise ValueError(f"a boundary is a Polygon or MultiPolygon, not {kind!r}")
    rings: list[Ring] = []
    for polygon in polygons:
        for index, coordinates in enumerate(polygon):
            ring = [(float(lon), float(lat)) for lon, lat, *_ in coordinates]
            if (_signed_area(ring) > 0) != (index == 0):
                ring.reverse()
            rings.append(ring)
    return rings


def boundary_path(city_code: str) -> Path:
    return BOUNDARY_DIR / f"{city_code.lower()}.json"


def boundary_files() -> list[Path]:
    return sorted(BOUNDARY_DIR.glob("*.json"))


def boundary_feature(path: Path) -> dict:
    """The one Feature a boundary file holds."""
    document = json.loads(path.read_text(encoding="utf-8"))
    features = document["features"] if document.get("type") == "FeatureCollection" else [document]
    if len(features) != 1:
        raise ValueError(f"{path.name} must hold exactly one feature, found {len(features)}")
    return features[0]


def boundary_digest(files: list[Path] | None = None) -> str:
    """The first 12 hex digits of a sha256 over every file's name and bytes,
    line endings folded to LF so a Windows checkout and CI agree."""
    digest = hashlib.sha256()
    for path in files if files is not None else boundary_files():
        digest.update(path.name.encode() + b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()[:12]


def boundary_files_by_country() -> dict[str, list[Path]]:
    countries: dict[str, list[Path]] = {}
    for path in boundary_files():
        countries.setdefault(path.stem[:2].upper(), []).append(path)
    return countries


def published_boundary_parquets() -> dict[str, tuple[str, str]]:
    """What BOUNDARY_PARQUETS must say for the files as they are."""
    return {
        country: (
            f"boundaries_{country.lower()}_{boundary_digest(files)}.parquet",
            " ".join(path.stem.upper() for path in files),
        )
        for country, files in boundary_files_by_country().items()
    }


def _get_range(url: str, span: str) -> tuple[int, bytes]:
    """(first byte's offset, the bytes) of one `Range: bytes={span}` request."""
    request = urllib.request.Request(
        url, headers={"User-Agent": "urban-tree-reporting boundaries", "Range": f"bytes={span}"}
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                data = response.read()
                if response.status != 206:
                    return 0, data  # the server ignored the range: this is the whole file
                # Content-Range: bytes 100-199/5000
                return int(response.headers["Content-Range"].split()[1].split("-")[0]), data
        except (OSError, http.client.HTTPException):  # a cut body is IncompleteRead, not an OSError
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))
    raise AssertionError("unreachable")


class RangedFile(io.RawIOBase):
    """A published parquet as a seekable file: its tail is fetched once, and
    anything before that is fetched as it is read.  `tile_trees.py`
    reads its staged files through this too."""

    def __init__(self, url: str):
        self._url = url
        self._tail_start, self._tail = _get_range(url, f"-{FOOTER_BYTES}")
        self._size = self._tail_start + len(self._tail)
        self._position = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._position = offset + {io.SEEK_SET: 0, io.SEEK_CUR: self._position, io.SEEK_END: self._size}[whence]
        return self._position

    def read(self, size: int = -1) -> bytes:
        start = self._position
        stop = self._size if size is None or size < 0 else min(self._size, start + size)
        if start >= stop:
            return b""
        head = b""
        if start < self._tail_start:
            first, data = _get_range(self._url, f"{start}-{min(stop, self._tail_start) - 1}")
            head = data[start - first :][: min(stop, self._tail_start) - start]
        data = head + self._tail[max(0, start - self._tail_start) : max(0, stop - self._tail_start)]
        if len(data) != stop - start:
            raise OSError(f"{self._url}: {len(data)} bytes of {stop - start} at {start}")
        self._position = stop
        return data


@lru_cache(maxsize=None)
def _published_country(country: str):
    """The country's parquet, opened (its footer read), and each city's row group."""
    import pyarrow.parquet as pq

    name, _ = BOUNDARY_PARQUETS[country]
    parquet = pq.ParquetFile(RangedFile(f"{BOUNDARY_PUBLIC_PREFIX}/{name}"))
    groups = {
        parquet.metadata.row_group(i).column(0).statistics.min: i for i in range(parquet.metadata.num_row_groups)
    }
    return parquet, groups


def _published_geometry(city_code: str) -> dict:
    """One city's polygon out of its country's parquet: what a worker reads."""
    parquet, groups = _published_country(city_code[:2])
    table = parquet.read_row_group(groups[city_code], columns=["geometry"])
    return json.loads(table["geometry"][0].as_py())


@lru_cache(maxsize=1)
def _codes() -> frozenset[str]:
    files = boundary_files()
    if files:
        return frozenset(path.stem.upper() for path in files)
    return frozenset(code for _, codes in BOUNDARY_PARQUETS.values() for code in codes.split())


def boundary_codes() -> tuple[str, ...]:
    """Every city with a boundary, sorted.  Reads no polygon."""
    return tuple(sorted(_codes()))


def has_boundary(city_code: str) -> bool:
    """Whether the city is a polygon.  Reads no polygon."""
    return city_code.upper() in _codes()


@lru_cache(maxsize=None)
def city_boundary(city_code: str) -> Boundary | None:
    """The city's polygon, or None for a city that is rectangles only."""
    city_code = city_code.upper()
    if not has_boundary(city_code):
        return None
    path = boundary_path(city_code)
    geometry = boundary_feature(path)["geometry"] if path.exists() else _published_geometry(city_code)
    return Boundary(rings_of(geometry))
