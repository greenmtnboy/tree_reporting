from __future__ import annotations

import json

import duckdb
import numpy as np
import pandas as pd
import polars as pl

from urban_tree_ml.config import InventoryConfig, ProjectConfig, taxonomy_path
from urban_tree_ml.splits import assign_spatial_splits
from urban_tree_ml.taxonomy import Taxonomy, build_taxonomy, encode_taxonomy
from urban_tree_ml.published_predictions import PREDICTION_COLUMNS, enrich_inventory

INVENTORY_COLUMNS = (
    "tree_id",
    "city",
    "data_source",
    "species",
    "plant_date",
    "diameter_at_breast_height",
    "latitude",
    "longitude",
)


def planted_after_imagery(frame: pd.DataFrame, cutoff) -> pd.Series:
    """Unknown dates stay eligible; same-day planting is not known to be later."""
    if cutoff is None:
        return pd.Series(False, index=frame.index)
    if "plant_date" not in frame:
        raise ValueError("plant_date is required when imagery.planting_date_cutoff is set")
    planted = pd.to_datetime(frame["plant_date"], errors="coerce", utc=True, format="mixed")
    return planted.dt.normalize().gt(pd.Timestamp(cutoff, tz="UTC"))


def _read_inventory(config: ProjectConfig) -> pd.DataFrame:
    names = {r[0] for r in duckdb.execute('DESCRIBE SELECT * FROM read_parquet(?)', [config.inventory.parquet_url]).fetchall()}
    columns = ", ".join([*INVENTORY_COLUMNS, *(c for c in (*PREDICTION_COLUMNS, 'published_tree_id') if c in names)])
    query = f"""
        select {columns}
        from read_parquet(?)
        where city = ?
          and latitude is not null
          and longitude is not null
          and isfinite(latitude)
          and isfinite(longitude)
          and latitude between -90 and 90
          and longitude between -180 and 180
    """
    parameters: list[object] = [config.inventory.parquet_url, config.inventory.city]
    frame = pl.from_arrow(duckdb.sql(query, params=parameters).to_arrow_table())
    return enrich_inventory(frame).to_pandas()


def _add_source_label_eligibility(
    frame: pd.DataFrame, inventory: InventoryConfig
) -> pd.DataFrame:
    """Keep every located tree while marking which optional labels are credible."""
    result = frame.copy()
    dbh = pd.to_numeric(result["diameter_at_breast_height"], errors="coerce")
    result["diameter_at_breast_height"] = dbh
    result["dbh_eligible"] = (
        np.isfinite(dbh) & dbh.between(inventory.min_dbh_in, inventory.max_dbh_in)
    )

    species = result["species"].astype("string").str.strip()
    result["species"] = species
    result["taxon_eligible"] = (
        species.notna()
        & species.ne("")
        & ~species.isin(inventory.excluded_species)
    )
    return result


def export_inventory(config: ProjectConfig) -> dict[str, object]:
    output_dir = config.paths.root / "inventory" / config.inventory.city.lower()
    output_dir.mkdir(parents=True, exist_ok=True)

    frame = _add_source_label_eligibility(_read_inventory(config), config.inventory)
    frame = assign_spatial_splits(frame, config.split, config.seed)
    training_rows = frame[
        (frame["split"] == "train") & frame["split_eligible"] & frame["taxon_eligible"]
    ]
    selected_taxonomy_path = taxonomy_path(config)
    if config.reference is not None:
        if not selected_taxonomy_path.exists():
            raise FileNotFoundError(
                f"reference taxonomy does not exist: {selected_taxonomy_path}"
            )
        taxonomy = Taxonomy(**json.loads(selected_taxonomy_path.read_text(encoding="utf-8")))
        taxonomy_source = str(selected_taxonomy_path.resolve())
    else:
        taxonomy = build_taxonomy(
            training_rows,
            min_species_examples=config.inventory.min_species_examples,
            max_species_classes=config.inventory.max_species_classes,
        )
        taxonomy_source = "local training split"
    frame = encode_taxonomy(frame, taxonomy)
    frame["genus_eligible"] = frame["taxon_eligible"] & frame["genus_id"].ge(0)
    frame["species_eligible"] = frame["taxon_eligible"] & frame["species_id"].ge(0)
    frame["dbh_log1p"] = np.nan
    frame.loc[frame["dbh_eligible"], "dbh_log1p"] = np.log1p(
        frame.loc[frame["dbh_eligible"], "diameter_at_breast_height"]
    )

    inventory_path = output_dir / "inventory.parquet"
    taxonomy_output_path = output_dir / "taxonomy.json"
    summary_path = output_dir / "summary.json"
    frame.to_parquet(inventory_path, index=False)
    taxonomy_output_path.write_text(
        json.dumps(taxonomy.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    eligible = frame[frame["split_eligible"]]
    label_columns = {
        "detection": None,
        "dbh": "dbh_eligible",
        "genus": "genus_eligible",
        "species": "species_eligible",
    }
    summary: dict[str, object] = {
        "city": config.inventory.city,
        "rows": len(frame),
        "eligible_rows": len(eligible),
        "eligible_labels": {
            "detection": len(eligible),
            "dbh": int(eligible["dbh_eligible"].sum()),
            "genus": int(eligible["genus_eligible"].sum()),
            "species": int(eligible["species_eligible"].sum()),
        },
        "selected_species": len(taxonomy.species),
        "selected_genera": len(taxonomy.genera),
        "taxonomy_source": taxonomy_source,
        "out_of_vocabulary": {
            "species_rows": int((frame["taxon_eligible"] & frame["species_id"].lt(0)).sum()),
            "genus_rows": int((frame["taxon_eligible"] & frame["genus_id"].lt(0)).sum()),
        },
        "split_rows": {
            name: int(count)
            for name, count in eligible.groupby("split", observed=True).size().items()
        },
        "split_labels": {
            str(split): {
                label: len(group) if column is None else int(group[column].sum())
                for label, column in label_columns.items()
            }
            for split, group in eligible.groupby("split", observed=True)
        },
        "paths": {
            "inventory": str(inventory_path),
            "taxonomy": str(taxonomy_output_path),
        },
    }
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary
