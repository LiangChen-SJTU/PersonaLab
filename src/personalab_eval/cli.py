"""Command-line entry point. Run only trusted adapters."""
import argparse
import importlib.metadata
import importlib.util
import json
import os
import sys
from pathlib import Path

from .core import _validate, evaluate, exit_code, load_cases
from .discovery import scan
from .reports import write_report


def _skill_source():
    modules = Path(__file__).resolve().parents[1]
    source = modules.parent / "skills" / "personalab-eval"
    if modules.name == "src" and (modules.parent / "pyproject.toml").is_file() and (source / "SKILL.md").is_file():
        return source
    # pip --target moves the data directory after RECORD was written.
    target = modules / "share" / "personalab" / "skills" / "personalab-eval"
    if (target / "SKILL.md").is_file():
        return target
    dist = importlib.metadata.distribution("personalab-eval")
    for entry in dist.files or ():
        if entry.as_posix().endswith("share/personalab/skills/personalab-eval/SKILL.md"):
            return Path(dist.locate_file(entry)).parent
    raise FileNotFoundError("Skill data is missing from the installed package")


def install_skill(parent):
    """Install only the two shipped files. Leave existing edits untouched."""
    source = _skill_source()
    dest = Path(parent).expanduser() / "personalab-eval"
    resources = {k: (source / k).read_bytes().replace(b"\r\n", b"\n")
                 for k in ("SKILL.md", "agents/openai.yaml")}
    if dest.exists():
        if all((dest / k).is_file() and (dest / k).read_bytes().replace(b"\r\n", b"\n") == v
               for k, v in resources.items()):
            return dest
        raise FileExistsError("Skill already exists with different content")
    dest.mkdir(parents=True)
    (dest / "agents").mkdir()
    for key, data in resources.items():
        with (dest / key).open("xb") as f:
            f.write(data)
    return dest


def _adapter(path):
    file = Path(path).resolve(strict=True)
    spec = importlib.util.spec_from_file_location("_personalab_target", file)
    if not spec or not spec.loader or file.suffix != ".py":
        raise ValueError("Expected a trusted .py adapter")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    sys.path.insert(0, str(file.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(file.parent))
    if not callable(getattr(module, "open_session", None)):
        raise TypeError("Missing open_session")
    return module.open_session


def main(argv=None):
    parser = argparse.ArgumentParser(prog="personalab", description="Local agent evaluation")
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("scan", help="List Python entry points without importing them")
    inspect.add_argument("root")
    skill = sub.add_parser("install-skill", help="Install the bundled Codex skill without replacing edits")
    default_dir = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "skills"
    skill.add_argument("--dir", default=default_dir, help="Parent directory for personalab-eval/")
    run = sub.add_parser("run", help="Execute a trusted adapter in this process")
    run.add_argument("--adapter", required=True)
    run.add_argument("--cases", required=True)
    run.add_argument("--variant", action="append", help="Repeat for comparison. Default A.")
    run.add_argument("--out", default="personalab-report")
    try:
        args = parser.parse_args(argv)
        if args.command == "install-skill":
            try:
                print(install_skill(args.dir))
            except FileExistsError:
                print("Skill directory differs. Compare files or choose a fresh --dir.", file=sys.stderr)
                return 2
            return 0
        if args.command == "scan":
            print(json.dumps(scan(args.root), ensure_ascii=False, indent=2))
            return 0
        cases = load_cases(args.cases)
        variants = args.variant or ["A"]
        _validate(cases, variants)
        session = _adapter(args.adapter)
        report = evaluate(session, cases, variants)
        path = write_report(report, args.out)
        print(json.dumps(report["by_variant"], ensure_ascii=False))
        print(path / "report.html")
        return exit_code(report)
    except Exception as exc:
        print(f"Could not run evaluation ({type(exc).__name__}). Check inputs and adapter.", file=sys.stderr)
        return 2
