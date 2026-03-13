"""
cli.py
------
Command-line interface for multiqc_mapper.

Commands
--------
    multiqc-mapper discover <multiqc_data_dir> [-o concepts.yaml]
        Reads multiqc.parquet and emits a template concepts.yaml with one
        concept per (anchor, metric) pair, annotated with MultiQC metadata.

    multiqc-mapper resolve <multiqc_data_dir> <concepts.yaml>
                           [-o unified.tsv] [--format tsv|parquet|csv]
                           [--drop-unresolved]
        Applies concepts.yaml to multiqc.parquet and writes a unified
        long-format table.

    multiqc-mapper validate <multiqc_data_dir> <concepts.yaml>
        Checks that every source in concepts.yaml actually exists in the
        parquet and reports missing or duplicate mappings.

    multiqc-mapper list-metrics <multiqc_data_dir>
        Pretty-prints every (anchor, metric) pair found in the parquet.
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(argv=None):
    import argparse
    from . import __version__

    parser = argparse.ArgumentParser(
        prog="multiqc-mapper",
        description="Normalize MultiQC metrics across tools into a unified table.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # ---- discover ----
    p_disc = sub.add_parser(
        "discover",
        help="Auto-generate a concepts.yaml template from multiqc.parquet",
    )
    p_disc.add_argument("multiqc_data_dir", type=Path)
    p_disc.add_argument(
        "-o", "--output", type=Path, default=None,
        help="Output path (default: stdout)",
    )

    # ---- resolve ----
    p_res = sub.add_parser(
        "resolve",
        help="Apply concepts.yaml to produce a unified long-format table",
    )
    p_res.add_argument("multiqc_data_dir", type=Path)
    p_res.add_argument("concepts_yaml", type=Path)
    p_res.add_argument(
        "-o", "--output", type=Path, default=None,
        help="Output path (default: stdout for tsv/csv, required for parquet)",
    )
    p_res.add_argument(
        "--format", choices=["tsv", "csv", "parquet"], default="tsv",
        help="Output format (default: tsv)",
    )
    p_res.add_argument(
        "--drop-unresolved", action="store_true",
        help="Exclude (anchor, metric) pairs not in concepts.yaml",
    )

    # ---- validate ----
    p_val = sub.add_parser(
        "validate",
        help="Check concepts.yaml against multiqc.parquet",
    )
    p_val.add_argument("multiqc_data_dir", type=Path)
    p_val.add_argument("concepts_yaml", type=Path)

    # ---- list-metrics ----
    p_list = sub.add_parser(
        "list-metrics",
        help="List all (anchor, metric) pairs in the parquet",
    )
    p_list.add_argument("multiqc_data_dir", type=Path)
    p_list.add_argument("--shared-key", action="store_true",
                        help="Also show shared_key for each metric")

    # ---- version ---
    p_version = sub.add_parser(
        "version",
        help="Print version"
    )

    args = parser.parse_args(argv)

    if args.command == "discover":
        _cmd_discover(args)
    elif args.command == "version":
        _cmd_version(args)
    elif args.command == "resolve":
        _cmd_resolve(args)
    elif args.command == "validate":
        _cmd_validate(args)
    elif args.command == "list-metrics":
        _cmd_list_metrics(args)


# ---------------------------------------------------------------------------
# Command implementations
# ---------------------------------------------------------------------------


def _cmd_version(args):
    from . import __version__
    print(__version__)

def _cmd_discover(args):
    from .discover import discover_concepts

    result = discover_concepts(args.multiqc_data_dir)

    # Custom YAML dumper that keeps note as a block scalar
    class _BlockStr(str):
        pass

    def _block_representer(dumper, data):
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")

    yaml.add_representer(_BlockStr, _block_representer)

    # Wrap note as block scalar
    if "note" in result:
        result["note"] = _BlockStr(result["note"])

    content = yaml.dump(result, default_flow_style=False, allow_unicode=True, sort_keys=False)

    if args.output:
        args.output.write_text(content)
        print(f"Wrote {args.output}", file=sys.stderr)
        _print_shared_key_summary(result)
    else:
        print(content)


def _print_shared_key_summary(result: dict):
    """Print a summary of shared_key groups to stderr."""
    from collections import defaultdict
    groups = defaultdict(list)
    for concept_key, concept in result.get("concepts", {}).items():
        sk = concept.get("shared_key")
        if sk:
            groups[sk].append(concept_key)

    if not groups:
        return

    print("\nshared_key groups (candidates for merging):", file=sys.stderr)
    for sk, keys in sorted(groups.items()):
        if len(keys) > 1:
            print(f"  {sk}:", file=sys.stderr)
            for k in keys:
                print(f"    - {k}", file=sys.stderr)


def _cmd_resolve(args):
    from .mapper import ConceptRegistry, resolve

    registry = ConceptRegistry.from_yaml(args.concepts_yaml)
    df = resolve(
        args.multiqc_data_dir,
        registry,
        include_unresolved=not args.drop_unresolved,
    )

    n_concepts = df["concept"].nunique()
    n_unresolved = df["concept"].isna().sum()
    print(
        f"Resolved {len(df)} rows | {n_concepts} concepts | "
        f"{n_unresolved} unresolved rows",
        file=sys.stderr,
    )

    if args.format == "parquet":
        if args.output is None:
            print("Error: --output is required for parquet format", file=sys.stderr)
            sys.exit(1)
        import pyarrow as pa
        import pyarrow.parquet as pq
        pq.write_table(pa.Table.from_pandas(df), args.output)
        print(f"Wrote {args.output}", file=sys.stderr)
    else:
        sep = "\t" if args.format == "tsv" else ","
        if args.output:
            df.to_csv(args.output, sep=sep, index=False)
            print(f"Wrote {args.output}", file=sys.stderr)
        else:
            print(df.to_csv(sep=sep, index=False), end="")


def _cmd_validate(args):
    import pyarrow.parquet as pq

    df = pq.read_table(args.multiqc_data_dir / "multiqc.parquet").to_pandas()
    obs = df[df["sample"].notna() & df["metric"].notna()]
    parquet_pairs = set(zip(obs["anchor"], obs["metric"]))

    with open(args.concepts_yaml) as f:
        raw = yaml.safe_load(f)

    ok = True
    seen: dict[tuple, list] = {}

    for concept_name, concept in raw.get("concepts", {}).items():
        for src in concept.get("sources", []):
            key = (src["anchor"], src["metric"])
            if key not in parquet_pairs:
                print(
                    f"MISSING  concept={concept_name!r}  "
                    f"anchor={src['anchor']!r}  metric={src['metric']!r}  "
                    f"(not found in parquet)"
                )
                ok = False
            seen.setdefault(key, []).append(concept_name)

    # Warn about duplicate mappings (same source in multiple concepts)
    for key, names in seen.items():
        if len(names) > 1:
            print(
                f"DUPLICATE  ({key[0]!r}, {key[1]!r}) mapped to "
                f"multiple concepts: {names}"
            )

    # Report unmapped parquet pairs
    mapped_pairs = set(seen.keys())
    unmapped = parquet_pairs - mapped_pairs
    if unmapped:
        print(f"\n{len(unmapped)} (anchor, metric) pairs in parquet not in concepts.yaml:")
        for anchor, metric in sorted(unmapped):
            print(f"  {anchor}  {metric}")

    if ok and not unmapped:
        print("OK — all parquet metrics are mapped and all sources exist.")
    elif ok:
        print(f"\nWarning: {len(unmapped)} metrics are not yet mapped (see above).")


def _cmd_list_metrics(args):
    import json
    import pyarrow.parquet as pq

    df = pq.read_table(args.multiqc_data_dir / "multiqc.parquet").to_pandas()
    obs = df[df["sample"].notna() & df["metric"].notna()].drop_duplicates(
        ["anchor", "section_key", "metric"]
    )

    current_anchor = None
    for _, row in obs.sort_values(["anchor", "metric"]).iterrows():
        if row["anchor"] != current_anchor:
            current_anchor = row["anchor"]
            print(f"\n[{current_anchor}]")
        if args.shared_key:
            meta = row.get("column_meta")
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = {}
            sk = (meta or {}).get("shared_key", "")
            print(f"  {row['metric']:50s}  shared_key={sk!r}")
        else:
            print(f"  {row['metric']}")


if __name__ == "__main__":
    main()
