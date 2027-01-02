"""Count authored physical source lines in two committed NetConsole product trees."""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import PurePosixPath

ROOTS = (
    "main.py", "src/netconsole/", "apps/desktop_electron/src/",
    "apps/desktop_electron/native/", "apps/desktop_renderer/src/", "apps/desktop_renderer/index.html",
)
EXT = {".py", ".ts", ".tsx", ".vue", ".js", ".jsx", ".css", ".scss", ".html", ".go", ".rs", ".sql"}
EXCLUDE_PARTS = {
    "node_modules", "dist", "target", "build", "vendor", "vendored", "third_party",
    "__generated__", "generated", "coverage", "__pycache__", "tests", "__tests__",
    "__mocks__", "fixtures", "__fixtures__", "docs",
}


def include(path: str) -> bool:
    if not any(path.startswith(root) if root.endswith("/") else path == root for root in ROOTS):
        return False
    p = PurePosixPath(path)
    if p.suffix.lower() not in EXT or EXCLUDE_PARTS.intersection(p.parts):
        return False
    if path.startswith("src/netconsole/tools/") and p.name not in {"export_worker_main.py", "__init__.py"}:
        return False  # Offline audit/replay tools, not a desktop runtime entry.
    return not (
        p.name.endswith(("_test.go", ".min.js", ".min.css"))
        or any(marker in p.name for marker in (".generated.", ".test.", ".spec."))
    )


def count(revision: str) -> dict:
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", revision + "^{commit}"], text=True
    ).strip()
    entries = subprocess.check_output(["git", "ls-tree", "-rz", commit]).split(b"\x00")
    by_ext: dict[str, dict[str, int]] = {}
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as reader:
        assert reader.stdin and reader.stdout
        for entry in entries:
            if not entry:
                continue
            header, name = entry.split(b"\t", 1)
            mode, kind, blob = header.split()
            path = name.decode("utf-8")
            if mode not in (b"100644", b"100755") or kind != b"blob" or not include(path):
                continue
            reader.stdin.write(blob + b"\n")
            reader.stdin.flush()
            oid, actual_kind, size = reader.stdout.readline().split()
            if oid != blob or actual_kind != b"blob":
                raise RuntimeError("unreadable source blob")
            data = reader.stdout.read(int(size))
            if len(data) != int(size) or reader.stdout.read(1) != b"\n":
                raise RuntimeError("incomplete source blob")
            group = by_ext.setdefault(PurePosixPath(path).suffix, {"files": 0, "lines": 0})
            group["files"] += 1
            group["lines"] += data.count(b"\n") + int(bool(data) and not data.endswith(b"\n"))
        reader.stdin.close()
        if reader.wait():
            raise RuntimeError("git cat-file failed")
    return {"commit": commit, "by_extension": by_ext,
            "lines": sum(g["lines"] for g in by_ext.values()),
            "files": sum(g["files"] for g in by_ext.values())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline")
    parser.add_argument("current")
    args = parser.parse_args()
    baseline, current = count(args.baseline), count(args.current)
    target = baseline["lines"] // 2
    print(json.dumps({"metric": "netconsole-product-physical-lines-v1", "baseline": baseline,
                      "current": current, "net_added_lines": current["lines"] - baseline["lines"],
                      "target_at_most": target, "lines_above_target": current["lines"] - target},
                     indent=2, sort_keys=True))
