"""Normalized API-request comparison for the UI-pass v2 rework.

Uses network.log (watchPage API calls) when present, otherwise the API
resource snapshots inside Playwright trace.zip archives (direct APIRequestContext
calls excluded). Normalizes UUID / long hex / ISO / local origin.

Usage: python compare-network.py <candidate-root> <base-r2-root> <base-72c513f-root> <out.txt> <out.json>
"""
from __future__ import annotations

import json
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
HEX_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z")
ORIGIN_RE = re.compile(r"https?://(?:127\.0\.0\.1|localhost):\d+")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def norm(url: str) -> str:
    value = ORIGIN_RE.sub("http://<LOCAL>", url)
    value = UUID_RE.sub("<UUID>", value)
    value = HEX_RE.sub("<HEX>", value)
    value = ISO_RE.sub("<ISO>", value)
    return DATE_RE.sub("<DATE>", value)


def parse_log(path: Path) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) >= 4 and parts[1] in {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}:
            method, status, url = parts[1], parts[2], parts[3]
        else:
            m = re.search(r"\b(GET|POST|PUT|PATCH|DELETE|OPTIONS)\s+(\d{3})\s+(https?://\S+)", line)
            if not m:
                continue
            method, status, url = m.group(1), m.group(2), m.group(3)
        if "/api/" not in url or "/src/api/" in url:
            continue
        rows.append((method, status, norm(url)))
    return rows


def parse_traces(paths: list[Path]) -> tuple[list[tuple[str, str, str]], list[str]]:
    rows: list[tuple[str, str, str]] = []
    external: list[str] = []
    for path in paths:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                if not name.endswith(".network"):
                    continue
                data = zf.read(name).decode("utf-8", "replace")
                for line in data.splitlines():
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if item.get("type") != "resource-snapshot":
                        continue
                    snap = item.get("snapshot", {})
                    req = snap.get("request", {})
                    url = req.get("url", "")
                    method = req.get("method", "")
                    status = str(snap.get("response", {}).get("status", ""))
                    if not ORIGIN_RE.match(url):
                        external.append(url)
                        continue
                    path_part = re.sub(r"^https?://[^/]+", "", url)
                    if not path_part.startswith("/api/"):
                        continue
                    rows.append((method, status, norm(url)))
    return rows, external


def load_source(directory: Path, prefer_log: bool = True) -> tuple[str, list[tuple[str, str, str]], list[str]]:
    log = directory / "network.log"
    if prefer_log and log.exists():
        return "network.log", parse_log(log), []
    traces = sorted(directory.rglob("trace.zip"))
    if not traces:
        return "missing", [], []
    rows, external = parse_traces(traces)
    return f"trace.zip x{len(traces)}", rows, external


def summarize_diff(base: list[tuple[str, str, str]], cand: list[tuple[str, str, str]]) -> tuple[int, list[list[object]]]:
    bc, cc = Counter(base), Counter(cand)
    diffs: list[list[object]] = []
    for key in sorted(set(bc) | set(cc)):
        if bc[key] != cc[key]:
            diffs.append([f"{key[0]} {key[1]} {key[2]}", bc[key], cc[key]])
    return sum(abs(bc[k] - cc[k]) for k in set(bc) | set(cc)), diffs


def main() -> int:
    cand_root = Path(sys.argv[1])
    base_root = Path(sys.argv[2])
    base72_root = Path(sys.argv[3])
    out_txt = Path(sys.argv[4])
    out_json = Path(sys.argv[5])

    specs = [
        ("m1-runtime", "r2-art-m1-runtime", None),
        ("m10-hunt-ui", "r2-art-m10-hunt-ui", None),
        ("m10-demo", "r2-art-m10-demo", None),
        ("m11-demo", "r2-art-m11-demo-run2", "base-art-m11-demo"),
        ("m11-runtime.probe", "r2-art-m11-runtime.probe", None),
        ("m12-copilot", "r2-art-m12-copilot", None),
        ("m13-cti-loop", "r2-art-m13-cti-loop", None),
        ("ui-pass", "r2-art-ui-pass", None),
        ("ui-pass-v2", None, None),
    ]

    lines: list[str] = []
    result: dict[str, object] = {}
    lines.append("Normalized API-request comparison - UI-pass v2 rework candidate")
    lines.append("Normalization: UUID-> <UUID>, hex>=32-> <HEX>, ISO/date-> <TS>, local origin-> http://<LOCAL>")
    lines.append("Mode: network.log when present (watchPage API calls), else API resource-snapshots from trace.zip")
    lines.append("Baseline a6a8765 uses m11-demo run2 (134 requests; run1 had 132 due to timing variance documented in ui-redesign-verify-r2)")
    lines.append("")
    for spec, base_name, base72_name in specs:
        cand_dir = cand_root / spec
        c_mode, c_rows, c_ext = load_source(cand_dir)
        row: dict[str, object] = {
            "candidateMode": c_mode,
            "candidateCount": len(c_rows),
            "candidateExternal": len(c_ext),
            "candidateUnique": len(set(c_rows)),
        }
        lines.append(f"== {spec} ==")
        lines.append(f"candidate: {c_mode} count={len(c_rows)} unique={len(set(c_rows))} external={len(c_ext)}")
        if c_ext:
            lines.append(f"  candidate external sample: {sorted(set(c_ext))[:5]}")
        for label, root, name in [("vs a6a8765", base_root, base_name), ("vs 72c513f", base72_root, base72_name)]:
            if not name:
                continue
            bdir = root / name
            if not bdir.exists():
                lines.append(f"  {label}: baseline dir missing: {bdir}")
                continue
            b_mode, b_rows, b_ext = load_source(bdir)
            total, diffs = summarize_diff(b_rows, c_rows)
            row[label] = {
                "baselineMode": b_mode,
                "baselineCount": len(b_rows),
                "baselineExternal": len(b_ext),
                "multisetDiffCount": total,
                "diff": diffs,
            }
            lines.append(
                f"  {label}: baseline {b_mode} count={len(b_rows)} external={len(b_ext)} multisetDiff={total} {json.dumps(diffs, ensure_ascii=False)}"
            )
        result[spec] = row
        lines.append("")

    out_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
