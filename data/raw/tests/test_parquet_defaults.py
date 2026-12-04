"""Every parquet the project builds is written as Parquet v2 with zstd.

`data/trilogy.toml`'s `[parquet]` section sets it for every datasource build
and `copy into`. pytrilogy older than 0.3.561 only warns about an unknown
section and writes v1 Snappy, so the test reads the file through pytrilogy's
own config loader: a pin that cannot read it fails here, not silently in a
build.
"""

from __future__ import annotations

from pathlib import Path

from trilogy.execution.config import audit_config_file, load_config_file

CONFIG = Path(__file__).resolve().parents[2] / "trilogy.toml"


def test_project_writes_parquet_v2_zstd() -> None:
    assert load_config_file(CONFIG).parquet == {
        "parquet_version": "v2",
        "compression": "zstd",
    }


def test_parquet_section_audits_clean() -> None:
    assert not [w for w in audit_config_file(CONFIG) if "parquet" in w]
