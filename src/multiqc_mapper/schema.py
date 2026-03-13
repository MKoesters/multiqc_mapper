"""
Schema for concepts.yaml — the canonical concept registry.

The YAML structure mirrors this schema. Every field except `concept` and
`sources` is optional and purely for documentation.

Example
-------
version: "1.0"
generated_by: "multiqc-mapper discover"
multiqc_version: "1.33"

concepts:
  total_reads:
    title: "Total reads"
    description: "Total number of reads / records in the BAM file"
    unit: reads
    category: alignment
    shared_key: read_count          # MultiQC shared_key hint (optional)
    sources:
      - anchor: samtools-stats-dp   # MultiQC anchor (plot/table id)
        section_key: samtools-stats-dp_table
        metric: raw_total_sequences  # metric key in that anchor
        tool: samtools               # human label – does not affect matching
        namespace: "samtools stats: stats"
        title: "Total sequences"    # original MultiQC column title
      - anchor: rseqc_bam_stat
        section_key: rseqc_bam_stat_table
        metric: total_records
        tool: rseqc
        namespace: "RSeQC BAM stats: Bam Stat"
        title: "Total records"
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Source:
    """One (anchor, metric) pair in MultiQC output."""

    anchor: str
    metric: str
    # Optional documentation fields — do not affect resolution
    section_key: Optional[str] = None
    tool: Optional[str] = None          # e.g. "samtools", "rseqc"
    namespace: Optional[str] = None     # MultiQC namespace string
    title: Optional[str] = None         # MultiQC column title
    description: Optional[str] = None   # MultiQC column description
    shared_key: Optional[str] = None    # MultiQC shared_key

    def match_key(self) -> tuple[str, str]:
        """Canonical (anchor, metric) tuple used for DataFrame lookups."""
        return (self.anchor, self.metric)

    @classmethod
    def from_dict(cls, d: dict) -> "Source":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class Concept:
    """A canonical, tool-agnostic measurement concept."""

    name: str                           # concept key, e.g. "total_reads"
    sources: List[Source] = field(default_factory=list)
    # Documentation only
    title: Optional[str] = None
    description: Optional[str] = None
    unit: Optional[str] = None
    category: Optional[str] = None
    shared_key: Optional[str] = None    # dominant MultiQC shared_key

    @classmethod
    def from_dict(cls, name: str, d: dict) -> "Concept":
        sources = [Source.from_dict(s) for s in d.get("sources", [])]
        meta = {k: v for k, v in d.items()
                if k != "sources" and k in cls.__dataclass_fields__}
        return cls(name=name, sources=sources, **meta)

    def to_dict(self) -> dict:
        out: dict = {}
        for attr in ("title", "description", "unit", "category", "shared_key"):
            val = getattr(self, attr)
            if val is not None:
                out[attr] = val
        out["sources"] = []
        for s in self.sources:
            sd: dict = {"anchor": s.anchor, "metric": s.metric}
            for attr in ("section_key", "tool", "namespace", "title",
                         "description", "shared_key"):
                val = getattr(s, attr)
                if val is not None:
                    sd[attr] = val
            out["sources"].append(sd)
        return out


@dataclass
class ConceptFile:
    """Top-level structure of concepts.yaml."""

    version: str = "1.0"
    generated_by: Optional[str] = None
    multiqc_version: Optional[str] = None
    note: Optional[str] = None
    concepts: List[Concept] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> "ConceptFile":
        concepts = [
            Concept.from_dict(name, meta)
            for name, meta in d.get("concepts", {}).items()
        ]
        return cls(
            version=str(d.get("version", "1.0")),
            generated_by=d.get("generated_by"),
            multiqc_version=d.get("multiqc_version"),
            note=d.get("note"),
            concepts=concepts,
        )

    def to_dict(self) -> dict:
        out: dict = {"version": self.version}
        for attr in ("generated_by", "multiqc_version", "note"):
            val = getattr(self, attr)
            if val is not None:
                out[attr] = val
        out["concepts"] = {c.name: c.to_dict() for c in self.concepts}
        return out
