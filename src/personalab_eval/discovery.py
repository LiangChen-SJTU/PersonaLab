"""List likely local integration points without importing target code."""
import ast
import os
from pathlib import Path
import re

_SKIP = {"venv", "node_modules", "dist", "build", "site-packages", "__pycache__", "migrations"}
_HINTS = {
    "chat": r"(^|_)(chat|invoke|ainvoke|respond|turn|reply|ask|run_agent|send_message)(_|$)",
    "actions": r"(^|_)(tool|tools|dispatch|function_call|execute_tool|execute_action|record_tool)(_|$)",
    "state": r"(^|_)(snapshot|state|order|booking|task|list_runs|balance|read_state|get_status)(_|$)",
}


def scan(root):
    base = Path(root).resolve(strict=True)
    if not base.is_dir():
        raise ValueError("scan expects a directory")
    hits, skipped, scanned = [], 0, 0
    for folder, dirs, files in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP and not d.startswith(".")
                          and not (Path(folder) / d).is_symlink())
        for filename in sorted(files):
            path = Path(folder) / filename
            if path.suffix != ".py" or path.is_symlink() or filename.startswith("."):
                continue
            try:
                if not path.resolve().is_relative_to(base) or path.stat().st_size > 2_000_000:
                    skipped += 1
                    continue
                tree = ast.parse(path.read_bytes())
            except (OSError, SyntaxError, ValueError, RecursionError, UnicodeError):
                skipped += 1
                continue
            scanned += 1
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                words = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", node.name).lower()
                for role, hint in _HINTS.items():
                    if re.search(hint, words):
                        hits.append({"kind": role, "symbol": node.name,
                                     "file": path.relative_to(base).as_posix(), "line": node.lineno})
    return {"files": scanned, "skipped": skipped, "candidates": hits}
