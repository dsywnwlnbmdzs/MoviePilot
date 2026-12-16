"""Reviewed, build-time compatibility repairs for two installed Python modules."""
from __future__ import annotations

import ast
import base64
import csv
import hashlib
import importlib.metadata as metadata
import io
import json
import sys
import warnings
from pathlib import Path


TARGETS = {"iterdir": "iterdir/__init__.py", "p115client": "p115client/tool/download.py"}
WALKERS = {"_iterdir_bfs", "_iterdir_bfs_async", "_iterdir_dfs", "_iterdir_dfs_async"}
MANIFEST = Path(sys.prefix) / "mp-python-compat.json"


def clean_compile(source, name):
    with warnings.catch_warnings():
        warnings.simplefilter("error", SyntaxWarning)
        compile(source, name, "exec", dont_inherit=True)


def patch_iterdir(source):
    tree = ast.parse(source)
    changes = []
    for fn in tree.body:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or fn.name not in WALKERS:
            continue
        for n in ast.walk(fn):
            if not isinstance(n, ast.Compare) or len(n.ops) != 1 or not isinstance(n.left, ast.Name) or n.left.id != "pred":
                continue
            value = n.comparators[0]
            if not isinstance(value, ast.Constant) or type(value.value) is not int:
                continue
            if isinstance(n.ops[0], ast.Is) and value.value == 0:
                new = "(type(pred) is int and pred == 0)"
            elif isinstance(n.ops[0], ast.IsNot) and value.value == 1:
                new = "not (type(pred) is int and pred == 1)"
            else:
                continue
            changes.append((fn.name, n, new))
    if not changes:
        return source, 0
    if len(changes) != 8 or any(sum(name == fn for name, _, _ in changes) != 2 for fn in WALKERS):
        raise ValueError("Unreviewed iterdir predicate layout")
    lines = source.encode("utf-8").splitlines(keepends=True)
    for _, n, new in sorted(changes, key=lambda x: (x[1].lineno, x[1].col_offset), reverse=True):
        if n.lineno != n.end_lineno:
            raise ValueError("Unreviewed multiline predicate")
        i = n.lineno - 1
        lines[i] = lines[i][:n.col_offset] + new.encode("ascii") + lines[i][n.end_col_offset:]
    return b"".join(lines).decode("utf-8"), len(changes)


def patch_p115client(source):
    tree = ast.parse(source)
    matches = []
    expected = ast.parse("for f in cache:\n    f.close()\nreturn len(cache)".replace("return len(cache)", "result = len(cache)")).body
    # The final return belongs to get_remaining_open_count's generator.
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.name != "get_remaining_open_count":
            continue
        for gen in fn.body:
            if not isinstance(gen, ast.FunctionDef) or gen.name != "gen_step":
                continue
            for node in gen.body:
                if not isinstance(node, ast.Try) or not node.finalbody:
                    continue
                tail = node.finalbody[-1]
                if not isinstance(tail, ast.Return):
                    continue
                if (len(node.finalbody) != 2 or node.handlers or node.orelse
                        or ast.dump(node.finalbody[0]) != ast.dump(expected[0])
                        or ast.dump(tail.value) != ast.dump(ast.parse("len(cache)", mode="eval").body)):
                    raise ValueError("Unreviewed p115client finally layout")
                matches.append((node, tail))
    if not matches:
        return source, 0
    if len(matches) != 1:
        raise ValueError("Ambiguous p115client finally layout")
    node, tail = matches[0]
    lines = source.splitlines(keepends=True)
    start = node.finalbody[0].lineno - 1
    header = start - 1
    if lines[header].strip() != "finally:" or tail.lineno != tail.end_lineno or tail.lineno != node.end_lineno:
        raise ValueError("Unreviewed p115client cleanup indentation")
    indent = " " * node.col_offset
    # Preserve the original partial-count result on ordinary exceptions. Unlike
    # return-in-finally, do not swallow cancellation/GeneratorExit/SystemExit.
    lines[tail.lineno - 1] = indent + "return len(cache)\n"
    lines[header:header] = [indent + "except Exception:\n", indent + "    pass\n"]
    return "".join(lines), 1


PATCHERS = {"iterdir": patch_iterdir, "p115client": patch_p115client}


def record_hash(data):
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode("ascii").rstrip("=")


def installed_files(package):
    dist = metadata.distribution(package)
    entries = list(dist.files or ())
    rel = TARGETS[package]
    targets = [p for p in entries if str(p) == rel]
    records = [p for p in entries if str(p).endswith(".dist-info/RECORD")]
    if len(targets) != 1 or len(records) != 1:
        raise ValueError(f"{package}: missing wheel RECORD entry")
    paths = [Path(dist.locate_file(x)) for x in (targets[0], records[0])]
    prefix = Path(sys.prefix).resolve()
    if any(p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(prefix) for p in paths):
        raise ValueError(f"{package}: unexpected dependency path")
    path, record = paths
    rows = list(csv.reader(io.StringIO(record.read_text(encoding="utf-8"))))
    indices = [i for i, row in enumerate(rows) if len(row) == 3 and row[0] == rel]
    if len(indices) != 1:
        raise ValueError(f"{package}: ambiguous wheel RECORD entry")
    i = indices[0]
    raw = path.read_bytes()
    if rows[i][1:] != [record_hash(raw), str(len(raw))]:
        raise ValueError(f"{package}: installed source digest mismatch")
    return dist.version, path, record, rows, i, raw


def apply():
    report = {}
    for package, rel in TARGETS.items():
        version, path, record, rows, i, raw = installed_files(package)
        fixed, count = PATCHERS[package](raw.decode("utf-8"))
        clean_compile(fixed, rel)
        final = fixed.encode("utf-8")
        if count:
            path.write_bytes(final)
            rows[i][1:] = [record_hash(final), str(len(final))]
            out = io.StringIO(newline="")
            csv.writer(out, lineterminator="\n").writerows(rows)
            record.write_text(out.getvalue(), encoding="utf-8")
            for cached in (path.parent / "__pycache__").glob(path.stem + ".*.pyc"):
                cached.unlink()
        report[package] = {"version": version, "changes": count,
                           "before": record_hash(raw), "after": record_hash(final)}
        print(f"PYTHON_COMPAT_{package.upper()}={count}", flush=True)
    MANIFEST.write_text(json.dumps(report, sort_keys=True) + "\n", encoding="utf-8")
    verify()


def verify():
    report = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if set(report) != set(TARGETS):
        raise ValueError("Compatibility manifest inventory mismatch")
    for package, rel in TARGETS.items():
        version, _, _, _, _, raw = installed_files(package)
        if report[package]["version"] != version or report[package]["after"] != record_hash(raw):
            raise ValueError(f"{package}: compatibility manifest mismatch")
        clean_compile(raw, rel)
    print("PYTHON_COMPAT_WARNINGS=OK", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["apply"]:
        apply()
    elif sys.argv[1:] == ["verify"]:
        verify()
    else:
        raise SystemExit("Usage: patch_python_warnings.py apply|verify")
