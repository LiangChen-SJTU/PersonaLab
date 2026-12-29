"""Command-line entry point. Run only trusted adapters."""
import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

from .core import _validate, evaluate, exit_code, load_cases
from .discovery import scan
from .exploration import explore, validate_plan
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


_V1 = {
    "SKILL.md": "6e87c6501693c837018d49d01234ea776aec790ec1894b4df515de3c95c0fbd1",
    "agents/openai.yaml": "b45abd37fc7e5acfb325eb06e2d249a1b21e1317487277dbdf79c8173e5305c1",
}


def install_skill(parent, upgrade=False):
    """Install only the two shipped files. Leave existing edits untouched."""
    source = _skill_source()
    dest = Path(parent).expanduser() / "personalab-eval"
    resources = {k: (source / k).read_bytes().replace(b"\r\n", b"\n")
                 for k in ("SKILL.md", "agents/openai.yaml")}
    if dest.exists():
        if dest.is_symlink() or (dest / "agents").is_symlink():
            raise FileExistsError("Linked skill directory")
        existing = {k: (dest / k).read_bytes().replace(b"\r\n", b"\n") for k in resources
                    if (dest / k).is_file() and not (dest / k).is_symlink()}
        if existing == resources:
            return dest
        if not upgrade or existing.keys() != resources.keys() or any(
                v != resources[k] and hashlib.sha256(v).hexdigest() != _V1[k] for k, v in existing.items()):
            raise FileExistsError("Skill already exists with different content")
        for k, data in resources.items():
            if existing[k] == data:
                continue
            target = dest / k
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
                name = Path(f.name)
                f.write(data)
            try:
                if target.read_bytes().replace(b"\r\n", b"\n") != existing[k]:
                    raise FileExistsError("Concurrent edit")
                os.replace(name, target)
            finally:
                name.unlink(missing_ok=True)
        return dest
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
    skill.add_argument("--upgrade", action="store_true", help="Upgrade an unedited v0.1 Skill")
    run = sub.add_parser("run", help="Execute a trusted adapter in this process")
    run.add_argument("--adapter", required=True)
    run.add_argument("--cases", required=True)
    run.add_argument("--variant", action="append", help="Repeat for comparison. Default A.")
    run.add_argument("--out", default="personalab-report")
    search = sub.add_parser("explore", help="Explore follow-ups from live replies, actions and state")
    search.add_argument("--adapter", required=True)
    search.add_argument("--cases", required=True, help="Local seed cases")
    search.add_argument("--variant", default="A", help="One isolated target per exploration")
    search.add_argument("--profile", help="JSON rules for domain-specific probes")
    search.add_argument("--depth", type=int, default=2, help="Maximum probes per case, 1 to 10")
    search.add_argument("--budget", type=int, help="Initial sessions, 1 to 500. Defaults to number of seeds")
    search.add_argument("--rechecks", type=int, default=0, help="Extra fresh sessions for each failure, 0 to 3")
    search.add_argument("--out", default="personalab-exploration")
    try:
        args = parser.parse_args(argv)
        if args.command == "install-skill":
            try:
                print(install_skill(args.dir, args.upgrade))
            except FileExistsError:
                print("Skill directory differs. Compare files or choose a fresh --dir.", file=sys.stderr)
                return 2
            return 0
        if args.command == "scan":
            print(json.dumps(scan(args.root), ensure_ascii=False, indent=2))
            return 0
        cases = load_cases(args.cases)
        if args.command == "explore":
            profile = load_cases(args.profile) if args.profile is not None else None
            if args.profile is not None and not isinstance(profile, dict):
                raise ValueError("A profile must be an object")
            opts = dict(variant=args.variant, profile=profile,
                        budget=args.budget, depth=args.depth, rechecks=args.rechecks)
            validate_plan(cases, **opts)
            report = explore(_adapter(args.adapter), cases, **opts)
            path = write_report(report, args.out)
            print(json.dumps({"sessions": report["summary"], **report["exploration"]}, ensure_ascii=False))
            print(path / "report.html")
            return exit_code(report)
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
