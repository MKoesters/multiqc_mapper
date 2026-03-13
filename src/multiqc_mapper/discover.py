"""
discover.py
-----------
Reads a MultiQC output directory and auto-generates a concepts.yaml template.

Strategy
--------
1. Load multiqc.parquet → extract every (anchor, section_key, metric,
   column_meta) combination that has actual sample data.
2. Parse column_meta to recover: title, description, namespace, shared_key,
   suffix (unit hint).
3. Emit one concept per unique (anchor, metric) pair.  The concept key is
   constructed as  "<tool_slug>.<metric>" where tool_slug is derived from the
   namespace or anchor.
4. Group concepts that share the same shared_key under a YAML comment so the
   user can see which metrics are candidates for merging.

The generated YAML is intentionally 1-to-1 (no merging performed).  The user
edits it to consolidate cross-tool equivalents.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Optional

import pyarrow.parquet as pq


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _slug(text: str) -> str:
    """Convert arbitrary text to a safe YAML key slug."""
    text = text.lower()
    text = re.sub(r"[^a-z0-9_]+", "_", text)
    text = re.sub(r"_+", "_", text)
    return text.strip("_")


def _tool_from_namespace(namespace: Optional[str], anchor: str) -> str:
    """Derive a short tool name from the MultiQC namespace or anchor."""
    if namespace:
        # "samtools stats: stats" → "samtools"
        # "Mosdepth coverage" → "mosdepth"
        # "Picard CollectMultipleMetrics: InsertSizeMetrics" → "picard"
        # "RSeQC BAM stats: Bam Stat" → "rseqc"
        first = namespace.split(":")[0].strip().lower()
        first = re.sub(r"\s+", "_", first)
        return _slug(first)
    # Fallback: use anchor prefix
    return _slug(anchor.split("-")[0].split("_")[0])


def _unit_from_meta(meta: dict) -> Optional[str]:
    """Guess a human-readable unit from column_meta fields."""
    shared_key = meta.get("shared_key") or ""
    suffix = meta.get("suffix") or ""
    if shared_key == "read_count":
        return f"reads{(' ' + suffix) if suffix else ''}"
    if shared_key == "base_count":
        return f"bases{(' ' + suffix) if suffix else ''}"
    if suffix:
        return suffix
    return None


def _parse_meta(raw) -> dict:
    """Parse column_meta which may be a JSON string or already a dict."""
    if raw is None:
        return {}
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}
    if isinstance(raw, dict):
        return raw
    return {}


# ---------------------------------------------------------------------------
# Main discovery function
# ---------------------------------------------------------------------------

def discover_concepts(
    multiqc_data_dir: Path,
    multiqc_version: Optional[str] = None,
) -> dict:
    """
    Read a MultiQC output directory and return a concepts.yaml-compatible dict.

    Parameters
    ----------
    multiqc_data_dir:
        Path to the ``multiqc_data`` directory produced by MultiQC.
    multiqc_version:
        Optional MultiQC version string to embed in the output.

    Returns
    -------
    dict
        A dict that can be serialised directly with PyYAML to produce a valid
        concepts.yaml file.
    """
    parquet_path = multiqc_data_dir / "multiqc.parquet"
    if not parquet_path.exists():
        raise FileNotFoundError(
            f"multiqc.parquet not found in {multiqc_data_dir}.\n"
            "Make sure you are pointing at the multiqc_data directory and "
            "that MultiQC >= 1.25 was used (parquet output is new in 1.25)."
        )

    df = pq.read_table(parquet_path).to_pandas()

    # Try to extract MultiQC version from the data itself
    if multiqc_version is None:
        ver_col = df.get("multiqc_version") if hasattr(df, "get") else None
        if ver_col is not None and not df["multiqc_version"].isna().all():
            multiqc_version = str(df["multiqc_version"].dropna().iloc[0])
        else:
            # Try JSON config
            json_path = multiqc_data_dir / "multiqc_data.json"
            if json_path.exists():
                with open(json_path) as f:
                    jdata = json.load(f)
                multiqc_version = jdata.get("config_version")

    # Keep only rows that have sample-level observations
    obs = df[df["sample"].notna() & df["metric"].notna()].copy()

    # Deduplicate to one row per (anchor, section_key, metric)
    obs = obs.drop_duplicates(subset=["anchor", "section_key", "metric"])

    # Build concept entries
    # shared_key → list of concept keys (for grouping comments)
    shared_key_groups: defaultdict[str, list] = defaultdict(list)
    concepts: dict[str, dict] = {}

    for _, row in obs.iterrows():
        anchor = row["anchor"]
        section_key = row.get("section_key")
        metric = row["metric"]
        meta = _parse_meta(row.get("column_meta"))

        namespace = meta.get("namespace") or ""
        tool = _tool_from_namespace(namespace or None, anchor)
        shared_key = meta.get("shared_key") or None
        title = meta.get("title") or metric
        # Unescape HTML entities that MultiQC sometimes uses
        title = title.replace("&amp;", "&").replace("&gt;", ">").replace("&lt;", "<")
        description = meta.get("description") or None
        unit = _unit_from_meta(meta)

        # Concept key: "<tool>.<metric>"
        concept_key = f"{_slug(tool)}.{_slug(metric)}"

        source: dict = {
            "anchor": anchor,
            "metric": metric,
        }
        if section_key:
            source["section_key"] = section_key
        source["tool"] = tool
        if namespace:
            source["namespace"] = namespace
        if title and title != metric:
            source["title"] = title
        if description and description != title:
            source["description"] = description
        if shared_key:
            source["shared_key"] = shared_key

        concept: dict = {"sources": [source]}
        if title and title != metric:
            concept["title"] = title
        if description:
            concept["description"] = description
        if unit:
            concept["unit"] = unit
        if shared_key:
            concept["shared_key"] = shared_key

        concepts[concept_key] = concept

        if shared_key:
            shared_key_groups[shared_key].append(concept_key)

    # Build the output dict
    result: dict = {
        "version": "1.0",
        "generated_by": "multiqc-mapper discover",
    }
    if multiqc_version:
        result["multiqc_version"] = multiqc_version

    result["note"] = (
        "AUTO-GENERATED — edit this file to merge equivalent metrics across "
        "tools.\n"
        "Each concept key (e.g. 'samtools.total_reads') maps to the "
        "(anchor, metric) pair\n"
        "in the MultiQC parquet.  To unify cross-tool equivalents, add "
        "multiple entries\n"
        "under 'sources:' and pick a meaningful concept key.\n\n"
        "Concepts sharing the same 'shared_key' are likely measuring the "
        "same quantity\n"
        "in different tools — they are good candidates for merging.\n\n"
        "shared_key groups discovered in this run:\n" +
        "\n".join(
            f"  {sk}: {', '.join(keys)}"
            for sk, keys in sorted(shared_key_groups.items())
        )
    )

    result["concepts"] = concepts
    return result
