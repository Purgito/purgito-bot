#!/usr/bin/env python3
"""Informe de rendimiento a partir de las líneas `perf_summary` de las sondas.

Lee el log (stdin o archivos; p. ej. `journalctl -u bot-purg -o short-iso | grep perf_summary`),
fusiona las ventanas (sumando los conteos por cubeta, NO promediando percentiles) y calcula
p50/p95/p99 del periodo. Con `--split AAAA-MM-DDTHH:MM` compara ANTES y DESPUÉS.

No contiene ni necesita contenido de usuarios: las líneas solo traen nombres de etapa,
etiquetas cerradas, duraciones agregadas y contadores.

  scripts/perf_report.py perf.log
  scripts/perf_report.py perf.log --split 2026-11-14T00:00 --stage gif.total --stage lock.hold
  scripts/perf_report.py perf.log --since 2026-11-14T00:00 --until 2026-11-15T00:00 --json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import perf_probes as pp  # noqa: E402

_LINE_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?)?.*?perf_summary (?P<json>\{.*\})\s*$"
)


def parse(lines, since=None, until=None):
    """Devuelve [(ts, row)] de las líneas perf_summary dentro del rango."""
    out = []
    for line in lines:
        m = _LINE_RE.match(line.strip())
        if not m:
            continue
        ts = (m.group("ts") or "").replace(" ", "T")
        if since and ts and ts < since:
            continue
        if until and ts and ts >= until:
            continue
        try:
            data = json.loads(m.group("json"))
        except json.JSONDecodeError:
            continue
        for row in data.get("rows", []):
            out.append((ts, row))
    return out


def merge(entries):
    """Fusiona filas por (kind, name, label)."""
    agg: dict = {}
    for _ts, r in entries:
        key = (r["kind"], r["name"], r["label"])
        a = agg.setdefault(key, {"n": 0, "b": None, "sum": 0.0, "max": 0.0})
        a["n"] += r["n"]
        if r["kind"] in ("ms", "kib", "n"):
            a["sum"] += r.get("mean", 0) * r["n"]
            a["max"] = max(a["max"], r.get("max", 0))
            b = r.get("b")
            if b:
                a["b"] = b[:] if a["b"] is None else [x + y for x, y in zip(a["b"], b)]
        elif r["kind"] == "gauge":
            a["n"] = r["n"]
    rows = []
    for (kind, name, label), a in agg.items():
        row = {"kind": kind, "name": name, "label": label, "n": a["n"]}
        if a["b"] is not None:
            bounds = pp._BOUNDS[kind]
            row.update(
                mean=round(a["sum"] / a["n"], 2) if a["n"] else 0,
                p50=round(pp.quantile(a["b"], bounds, 0.50, a["max"]), 1),
                p95=round(pp.quantile(a["b"], bounds, 0.95, a["max"]), 1),
                p99=round(pp.quantile(a["b"], bounds, 0.99, a["max"]), 1),
                max=round(a["max"], 1),
            )
        rows.append(row)
    rows.sort(key=lambda r: (r["name"], r["label"]))
    return rows


def _select(rows, stages):
    if not stages:
        return rows
    return [
        r
        for r in rows
        if any(r["name"] == s or r["name"].startswith(s + ".") for s in stages)
    ]


def _fmt_table(rows) -> str:
    lines = [
        "| etapa | etiqueta | n | media | p50 | p95 | p99 | máx |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        if "p50" in r:
            lines.append(
                f"| {r['name']} | {r['label']} | {r['n']} | {r['mean']} | {r['p50']} | {r['p95']} | {r['p99']} | {r['max']} |"
            )
        else:
            lines.append(f"| {r['name']} | {r['label']} | {r['n']} | | | | | |")
    return "\n".join(lines)


def compare(before, after) -> str:
    idx = {(r["name"], r["label"]): r for r in before}
    lines = [
        "| etapa | etiqueta | n antes→después | p50 | p95 | p99 | Δp95 |",
        "|---|---|---|---|---|---|---:|",
    ]
    for r in after:
        b = idx.get((r["name"], r["label"]))
        if "p50" not in r or not b or "p50" not in b:
            continue
        d95 = f"{(r['p95'] - b['p95']) / b['p95'] * 100:+.0f}%" if b["p95"] else "n/d"
        lines.append(
            f"| {r['name']} | {r['label']} | {b['n']}→{r['n']} | {b['p50']}→{r['p50']} | {b['p95']}→{r['p95']} | {b['p99']}→{r['p99']} | {d95} |"
        )
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("files", nargs="*", help="logs (stdin si no hay)")
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--split", help="instante que separa ANTES de DESPUÉS")
    ap.add_argument(
        "--stage", action="append", help="filtra por etapa o prefijo (repetible)"
    )
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    lines = []
    for f in args.files or ["-"]:
        lines += (
            (sys.stdin if f == "-" else open(f, encoding="utf-8", errors="replace"))
            .read()
            .splitlines()
        )
    if args.split:
        before = _select(merge(parse(lines, args.since, args.split)), args.stage)
        after = _select(merge(parse(lines, args.split, args.until)), args.stage)
        print(
            json.dumps({"before": before, "after": after})
            if args.json
            else compare(before, after)
        )
        return 0
    rows = _select(merge(parse(lines, args.since, args.until)), args.stage)
    print(json.dumps(rows) if args.json else _fmt_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
