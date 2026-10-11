"""Command line: ``ai4a analyze | validate | derive | run | schema``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .generator import DerivationError, derive, write_artifacts
from .metamodel import AgenticSystem
from .variability import DomainConfiguration, FeatureModel


def cmd_analyze(args: argparse.Namespace) -> int:
    fm = FeatureModel.load(args.feature_model)
    print(f"feature model: {args.feature_model}")
    print(f"features: {len(fm.feature_names)}  constraints: {len(fm.constraints())}")
    print(f"void: {fm.is_void()}  dead features: {fm.dead_features() or 'none'}")
    print(f"valid configurations: {fm.count_configurations()}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    config = DomainConfiguration.load(args.configuration)
    result = FeatureModel.load(config.resolve(config.feature_model)).validate(config.features)
    if result.valid:
        print(f"'{config.name}' is a valid configuration: {', '.join(result.features)}")
        return 0
    print(f"'{config.name}' is NOT a valid configuration:")
    for error in result.errors:
        print(f"  - {error}")
    return 1


def cmd_derive(args: argparse.Namespace) -> int:
    config = DomainConfiguration.load(args.configuration)
    try:
        system, report = derive(config)
    except DerivationError as exc:
        print(exc, file=sys.stderr)
        return 1
    out = Path(args.output or Path("build") / config.name)
    target = write_artifacts(system, out)
    print(f"derived '{config.name}' -> {target}")
    for label, kept in report.kept.items():
        removed = report.removed.get(label) or []
        print(f"  {label}: kept {len(kept)}" + (f", removed {removed}" if removed else ""))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from .runtime import SystemRunner  # imported here: heavier dependencies

    system = AgenticSystem.model_validate_json(Path(args.system).read_text(encoding="utf-8"))
    inputs = {}
    for item in args.input:
        key, _, value = item.partition("=")
        inputs[key] = Path(value[1:]).read_text(encoding="utf-8") if value.startswith("@") else value
    runner = SystemRunner(system)
    result = runner.start(inputs)
    while result.status == "waiting_for_validation":
        pending = result.pending
        print(f"\n--- validation by {pending['validator']}: {pending['instructions']}\n")
        print(pending["content"] if isinstance(pending["content"], str)
              else json.dumps(pending["content"], indent=2, ensure_ascii=False))
        if args.approve:
            decision = {"approved": True, "comment": "auto-approved (--approve)"}
        else:
            answer = input("\napprove? [y]es / [n]o: ").strip().lower()
            decision = {"approved": answer.startswith("y"), "comment": ""}
        result = runner.resume(decision)
    print(f"\nstatus: {result.status}")
    if args.show:
        for key in args.show:
            value = result.data.get(key)
            print(f"\n[{key}]\n" + (value if isinstance(value, str)
                                    else json.dumps(value, indent=2, ensure_ascii=False)))
    if result.trace:
        print("\ntrace:")
        for entry in result.trace:
            print(f"  {entry['step']:<18} {entry['kind']:<9} {entry['performer']:<6} "
                  f"{entry['duration_ms']:>9.2f} ms")
    return 0 if result.status == "completed" else 2


def cmd_schema(args: argparse.Namespace) -> int:
    print(json.dumps(AgenticSystem.model_json_schema(), indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ai4a", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("analyze", help="analyze a feature model (void, dead features, size)")
    p.add_argument("feature_model")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("validate", help="check a domain configuration against its feature model")
    p.add_argument("configuration")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("derive", help="derive a system model from a domain configuration")
    p.add_argument("configuration")
    p.add_argument("-o", "--output", help="output directory (default: build/<name>)")
    p.set_defaults(func=cmd_derive)

    p = sub.add_parser("run", help="run a derived system model")
    p.add_argument("system", help="path to a derived system.json")
    p.add_argument("--input", action="append", default=[], metavar="KEY=VALUE|KEY=@FILE")
    p.add_argument("--approve", action="store_true", help="auto-approve validation steps")
    p.add_argument("--show", action="append", metavar="KEY", help="print a state value at the end")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("schema", help="print the metamodel as JSON Schema")
    p.set_defaults(func=cmd_schema)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
