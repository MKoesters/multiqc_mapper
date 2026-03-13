"""
multiqc_mapper
==============
A mapping layer that normalizes MultiQC metrics across tools into a unified
long-format table. Concepts are defined in a user-editable YAML file that
maps canonical concept names to the (anchor, metric) pairs MultiQC produces.

Quickstart
----------
    # 1. Auto-discover all metrics from a MultiQC output directory
    multiqc-mapper discover ./multiqc_data -o concepts.yaml

    # 2. Edit concepts.yaml to merge equivalent cross-tool metrics

    # 3. Resolve to a unified long-format table
    multiqc-mapper resolve ./multiqc_data concepts.yaml -o unified.tsv
"""

from .mapper import ConceptRegistry, resolve
from .discover import discover_concepts

__all__ = ["ConceptRegistry", "resolve", "discover_concepts"]
try:
    from importlib.metadata import version
    __version__ = version("multiqc-mapper")
except Exception:
    __version__ = "unknown"
