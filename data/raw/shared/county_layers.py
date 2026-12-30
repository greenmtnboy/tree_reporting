"""County tree layers several cities read, staged once as registers.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.

Pinellas County's inventory feeds twenty cities, East Baton Rouge Parish's
four and Sarasota County's four.  Each city used to ask the county's ArcGIS
layer for its own envelope, and probe the layer's edit date, on every refresh:
twenty-eight readers of three servers.  Now each layer is read whole by one
`register-{name}` job (`register_staging/portals.py`, the one file that knows
the addresses), and every city reads its envelope of the staged copy through
`StagedLayer`, which answers `iter_features` as the server did
(`shared/registers.py`; docs/LANDMARKS.md, "Shared registers").

The fields are declared here, beside the layer, so the copy carries what the
readers ask for: `StagedLayer` raises on a field the copy lacks.

**Freshness is the layer's own edit date.**  The register job stamps every
row with the layer's `editingInfo.dataLastEditDate` (`layer_last_edit`), so
a city's probe is the copy's newest stamp: an edit anywhere in the county
rebuilds every city in it, as it did when each city probed the layer.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from shared.registers import StagedLayer, register_updated_at, staged_features

TREES = "trees"


@dataclass(frozen=True)
class CountyLayer:
    register: str
    out_fields: str
    order_by: str
    # Coded-value domains the readers decode, staged as layers of their own.
    domains: tuple[str, ...] = ()

    @property
    def staged(self) -> StagedLayer:
        return StagedLayer(self.register, TREES)

    def modified_at(self) -> datetime:
        return register_updated_at(self.register, layer=TREES)

    def domain(self, field: str) -> dict[str, str]:
        """The field's coded-value domain as the layer published it, `{code: name}`."""
        if field not in self.domains:
            raise ValueError(f"the {self.register} register does not stage the {field} domain")
        return {
            (f.get("attributes") or {})["code"]: (f.get("attributes") or {})["name"]
            for f in staged_features(self.register, domain_layer(field))
        }


def domain_layer(field: str) -> str:
    return f"domain:{field}"


PINELLAS = CountyLayer(
    "pinellas",
    out_fields="OBJECTID,GLOBALID,SPECIES,DBH,HEIGHT_TOTAL",
    order_by="OBJECTID",
    domains=("SPECIES",),
)
BATON_ROUGE = CountyLayer(
    "batonrouge",
    out_fields=(
        "OBJECTID_1,GlobalID,LatinName,Status,OldStatus,DBH,Height,DatePlanted,RemovalDate,NumbStems,"
        + ",".join(f"STEM{i}" for i in range(1, 7))
    ),
    order_by="OBJECTID_1",
)
SARASOTA = CountyLayer(
    "sarasota",
    out_fields="objectid,treeid,genusname,diameterbreastheight,dateplanted,existstatus,treeheight",
    order_by="objectid",
)

COUNTY_LAYERS = {layer.register: layer for layer in (PINELLAS, BATON_ROUGE, SARASOTA)}
