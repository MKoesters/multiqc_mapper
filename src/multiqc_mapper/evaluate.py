"""
evaluate.py
-----------
Evaluate the quality of concept unification in a resolved DataFrame.

For each concept, reports:
  - How many tools report it (coverage)
  - Which tools
  - For multi-tool concepts: whether values agree across tools (concordance)

Concordance is measured as max absolute relative difference between tools
for the same (sample, concept) pair. A value of 0.0 means perfect agreement.

Usage (standalone):
    uv run python -m multiqc_mapper.evaluate unified.tsv

Usage (as a library):
    from multiqc_mapper.evaluate import evaluate
    summary, discordant = evaluate(df)
    print(summary)
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd


def evaluate(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Parameters
    ----------
    df : pd.DataFrame
        Output of multiqc_mapper.resolve() — long-format unified table.

    Returns
    -------
    summary : pd.DataFrame
        One row per concept with columns:
          concept, n_tools, tools, n_samples, is_merged,
          max_rel_diff, concordant (only meaningful when is_merged=True)

    discordant : pd.DataFrame
        Rows from the resolved df where cross-tool values diverge by >1%,
        with an added `rel_diff` column showing the relative difference.
    """
    rows = []
    discordant_rows = []

    for concept, grp in df.groupby("concept"):
        tools = sorted(grp["tool"].unique().tolist())
        n_tools = len(tools)
        n_samples = grp["sample"].nunique()
        is_merged = n_tools > 1

        max_rel_diff = None
        concordant = None

        if is_merged:
            # For each sample, compare values across tools
            pivot = (
                grp[grp["val_raw"].notna()]
                .pivot_table(index="sample", columns="tool", values="val_raw", aggfunc="first")
            )

            diffs = []
            for sample, srow in pivot.iterrows():
                vals = srow.dropna()
                if len(vals) < 2:
                    continue
                vmax, vmin = vals.max(), vals.min()
                denominator = max(abs(vmax), abs(vmin))
                if denominator == 0:
                    rel_diff = 0.0
                else:
                    rel_diff = abs(vmax - vmin) / denominator
                diffs.append((sample, rel_diff, dict(vals)))

            if diffs:
                max_rel_diff = max(d[1] for d in diffs)
                concordant = max_rel_diff <= 0.01  # within 1%

                # Collect discordant cases
                for sample, rel_diff, tool_vals in diffs:
                    if rel_diff > 0.01:
                        for tool, val in tool_vals.items():
                            discordant_rows.append({
                                "concept": concept,
                                "sample": sample,
                                "tool": tool,
                                "val_raw": val,
                                "rel_diff": rel_diff,
                            })

        rows.append({
            "concept": concept,
            "n_tools": n_tools,
            "tools": ", ".join(tools),
            "n_samples": n_samples,
            "is_merged": is_merged,
            "max_rel_diff": max_rel_diff,
            "concordant": concordant,
        })

    summary = pd.DataFrame(rows).sort_values(
        ["is_merged", "n_tools", "concept"], ascending=[False, False, True]
    ).reset_index(drop=True)

    discordant = (
        pd.DataFrame(discordant_rows) if discordant_rows
        else pd.DataFrame(columns=["concept", "sample", "tool", "val_raw", "rel_diff"])
    )

    return summary, discordant


def _print_report(summary: pd.DataFrame, discordant: pd.DataFrame) -> None:
    merged = summary[summary["is_merged"]]
    single = summary[~summary["is_merged"]]

    print(f"{'='*70}")
    print(f"CONCEPT UNIFICATION REPORT")
    print(f"{'='*70}")
    print(f"Total concepts : {len(summary)}")
    print(f"Merged (>1 tool): {len(merged)}")
    print(f"Single-tool    : {len(single)}")
    print()

    if not merged.empty:
        print("── MERGED CONCEPTS ─────────────────────────────────────────────────")
        for _, row in merged.iterrows():
            status = ""
            if row["concordant"] is True:
                status = "✓ concordant"
            elif row["concordant"] is False:
                rd = row["max_rel_diff"]
                status = f"⚠ divergent (max rel diff: {rd:.1%})"
            print(
                f"  {row['concept']:<40s}  tools=[{row['tools']}]  {status}"
            )
        print()

    if not discordant.empty:
        print("── DISCORDANT VALUES (rel diff > 1%) ───────────────────────────────")
        print(discordant.to_string(index=False))
        print()

    print("── SINGLE-TOOL CONCEPTS ─────────────────────────────────────────────")
    for _, row in single.iterrows():
        print(f"  {row['concept']:<40s}  tool={row['tools']}")


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if path is None or not path.exists():
        print("Usage: python -m multiqc_mapper.evaluate <unified.tsv>", file=sys.stderr)
        sys.exit(1)

    df = pd.read_csv(path, sep="\t")
    summary, discordant = evaluate(df)
    _print_report(summary, discordant)
