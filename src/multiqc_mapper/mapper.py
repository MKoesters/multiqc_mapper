"""
mapper.py
---------
Core resolution logic: apply a concepts.yaml mapping to a MultiQC parquet
file and produce a unified long-format DataFrame.

Output schema
-------------
Each row is one observation:

  sample      – sample name (from MultiQC)
  concept     – canonical concept key from concepts.yaml
  tool        – tool label from the source definition
  anchor      – original MultiQC anchor (table/plot id)
  section_key – original MultiQC section_key
  metric      – original MultiQC metric key
  val_raw     – raw numeric value
  val_fmt     – formatted string value (MultiQC display value)
  unit        – unit string from concept definition
  title       – human-readable title from concept or source
  description – description from concept or source

Unresolved rows
---------------
Any (anchor, metric) pair in the parquet that has no entry in concepts.yaml
is optionally emitted with concept=None so nothing is silently dropped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional, Union

import pandas as pd
import pyarrow.parquet as pq
import yaml

from .schema import ConceptFile, Source


# ---------------------------------------------------------------------------
# ConceptRegistry
# ---------------------------------------------------------------------------

class ConceptRegistry:
    """
    Loads concepts.yaml and provides O(1) lookups from
    (anchor, metric) → list[concept_name].
    """

    def __init__(self, concept_file: ConceptFile):
        self._file = concept_file
        # Build reverse index: (anchor, metric) → [(concept_name, Source)]
        self._index: dict[tuple[str, str], list[tuple[str, Source]]] = {}
        for concept in concept_file.concepts:
            for source in concept.sources:
                key = source.match_key()
                self._index.setdefault(key, []).append((concept.name, source))

    @classmethod
    def from_yaml(cls, path: Union[str, Path]) -> "ConceptRegistry":
        with open(path) as f:
            raw = yaml.safe_load(f)
        return cls(ConceptFile.from_dict(raw))

    @classmethod
    def from_dict(cls, d: dict) -> "ConceptRegistry":
        return cls(ConceptFile.from_dict(d))

    def lookup(
        self, anchor: str, metric: str
    ) -> list[tuple[str, Source]]:
        """Return [(concept_name, Source)] for the given (anchor, metric)."""
        return self._index.get((anchor, metric), [])

    def concepts(self):
        return self._file.concepts

    def __repr__(self):
        return (
            f"ConceptRegistry({len(self._file.concepts)} concepts, "
            f"{len(self._index)} source mappings)"
        )


# ---------------------------------------------------------------------------
# resolve()
# ---------------------------------------------------------------------------

def resolve(
    multiqc_data_dir: Union[str, Path],
    registry: ConceptRegistry,
    include_unresolved: bool = True,
) -> pd.DataFrame:
    """
    Apply a ConceptRegistry to a MultiQC output directory and return a
    unified long-format DataFrame.

    Parameters
    ----------
    multiqc_data_dir:
        Path to the ``multiqc_data`` directory.
    registry:
        A ConceptRegistry loaded from concepts.yaml.
    include_unresolved:
        If True (default), rows whose (anchor, metric) is not in the registry
        are included with concept=None.  Set to False to drop them.

    Returns
    -------
    pd.DataFrame with columns:
        sample, concept, tool, anchor, section_key, metric,
        val_raw, val_fmt, unit, title, description
    """
    parquet_path = Path(multiqc_data_dir) / "multiqc.parquet"
    df = pq.read_table(parquet_path).to_pandas()

    # Keep only sample-level rows
    obs = df[df["sample"].notna() & df["metric"].notna()].copy()

    # Parse column_meta once
    def _meta(raw) -> dict:
        if raw is None:
            return {}
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except Exception:
                return {}
        return raw if isinstance(raw, dict) else {}

    obs["_meta"] = obs["column_meta"].apply(_meta)

    records = []
    for _, row in obs.iterrows():
        anchor = row["anchor"]
        section_key = row.get("section_key")
        metric = row["metric"]
        sample = row["sample"]
        val_raw = row.get("val_raw")
        val_fmt = row.get("val_fmt")
        meta = row["_meta"]

        matches = registry.lookup(anchor, metric)

        if matches:
            for concept_name, source in matches:
                # Find the Concept object for unit / description
                concept_obj = next(
                    (c for c in registry.concepts() if c.name == concept_name),
                    None,
                )
                records.append({
                    "sample": sample,
                    "concept": concept_name,
                    "tool": source.tool or _tool_from_meta(meta, anchor),
                    "anchor": anchor,
                    "section_key": section_key,
                    "metric": metric,
                    "val_raw": val_raw,
                    "val_fmt": val_fmt,
                    "unit": (concept_obj.unit if concept_obj else None),
                    "title": (
                        source.title
                        or (concept_obj.title if concept_obj else None)
                        or meta.get("title")
                    ),
                    "description": (
                        source.description
                        or (concept_obj.description if concept_obj else None)
                        or meta.get("description")
                    ),
                })
        elif include_unresolved:
            records.append({
                "sample": sample,
                "concept": None,
                "tool": _tool_from_meta(meta, anchor),
                "anchor": anchor,
                "section_key": section_key,
                "metric": metric,
                "val_raw": val_raw,
                "val_fmt": val_fmt,
                "unit": None,
                "title": meta.get("title"),
                "description": meta.get("description"),
            })

    result = pd.DataFrame(records, columns=[
        "sample", "concept", "tool", "anchor", "section_key", "metric",
        "val_raw", "val_fmt", "unit", "title", "description",
    ])

    # Sort for a consistent, readable output
    result = result.sort_values(
        ["concept", "tool", "sample"],
        na_position="last",
    ).reset_index(drop=True)

    return result


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _tool_from_meta(meta: dict, anchor: str) -> Optional[str]:
    """Derive a short tool label from column_meta or anchor."""
    namespace = meta.get("namespace") or ""
    if namespace:
        import re
        first = namespace.split(":")[0].strip().lower()
        return re.sub(r"\s+", "_", first)
    import re
    return re.sub(r"[^a-z0-9]", "_", anchor.split("-")[0].split("_")[0].lower())
