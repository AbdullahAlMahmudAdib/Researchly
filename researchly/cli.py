"""Command-line interface for Researchly."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import PRODUCT_NAME, PRODUCT_TAGLINE, __version__, config_store, paths
from .providers import PROVIDER_ORDER, provider_label
from .runner import ConsoleLogger, ReportExportError, display_report, export_report, run_research
from .setup_wizard import SetupIO, run_setup
from .validation import sanitize_message

BANNER = """========================================
              RESEARCHLY
========================================
AI-Powered Autonomous Research Assistant"""

EXPORT_MENU = """Export formats:
1. Markdown
2. PDF
3. BibTeX
4. RIS
5. Skip"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="researchly",
        description=f"{PRODUCT_NAME} — {PRODUCT_TAGLINE}",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    setup = sub.add_parser("setup", help="run first-time configuration")
    setup.add_argument("--provider", choices=PROVIDER_ORDER)
    setup.add_argument("--model")
    setup.add_argument("--base-url")
    setup.add_argument("--api-key-env")
    setup.add_argument("--depth", choices=("quick", "standard", "deep"))
    setup.add_argument("--max-iterations", type=int)
    setup.add_argument("--non-interactive", action="store_true")
    setup.add_argument("--force", action="store_true")

    ask = sub.add_parser("ask", help="run a research question non-interactively")
    ask.add_argument("question", nargs="+")
    ask.add_argument("--depth", choices=("quick", "standard", "deep"))
    ask.add_argument("--max-iterations", type=int)
    ask.add_argument("--out", help="directory for reports and exports")
    ask.add_argument("--format", choices=("markdown", "pdf", "bibtex", "ris"))
    ask.add_argument("--no-memory", action="store_true")
    ask.add_argument("--no-verify", action="store_true")
    ask.add_argument("--json", action="store_true")

    sub.add_parser("mcp", help="start the MCP server over stdio")

    doctor = sub.add_parser("doctor", help="check configuration, provider, database and installation health")
    doctor.add_argument("--live", action="store_true", help="perform a real provider connectivity probe")

    config = sub.add_parser("config", help="show or manage configuration without revealing secrets")
    config_sub = config.add_subparsers(dest="config_command")
    show = config_sub.add_parser("show", help="display sanitized configuration")
    show.add_argument("--json", action="store_true")
    set_cmd = config_sub.add_parser("set", help="set a non-secret configuration value")
    set_cmd.add_argument("key")
    set_cmd.add_argument("value")
    unset = config_sub.add_parser("unset", help="clear an optional configuration value")
    unset.add_argument("key")
    config_sub.add_parser("path", help="print configuration and data directory paths")

    integrate = sub.add_parser("integrate", help="register the MCP server with an AI harness")
    integrate.add_argument("--harness", choices=("opencode", "claude", "both"), default="both")
    integrate.add_argument("--scope", help="global/project for OpenCode; user/project/local for Claude Code")
    integrate.add_argument("--force", action="store_true")
    integrate.add_argument("--yes", action="store_true")
    integrate.add_argument("--dry-run", action="store_true")
    return parser


def _load_config(required: bool = False, *, quiet: bool = False) -> dict[str, Any] | None:
    if not config_store.config_exists():
        if required:
            if not quiet:
                print(
                    "No configuration found. Run `researchly setup` first.",
                    file=sys.stderr,
                )
            return None
        return config_store.default_config()
    try:
        return config_store.load_config()
    except config_store.ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return None


def _apply_runtime(cfg: dict[str, Any]) -> None:
    config_store.apply_to_env(cfg)
    config_store.inject_secret(cfg)


def _interactive() -> int:
    print(BANNER)
    print()
    if not config_store.config_exists():
        if not sys.stdin.isatty():
            print(
                "No configuration found. Run `researchly setup` first, or use "
                "`researchly ask \"...\"`.",
                file=sys.stderr,
            )
            return 2
        code = run_setup(io=SetupIO())
        if code != 0:
            return code
    cfg = _load_config(required=True)
    if cfg is None:
        return 2
    _apply_runtime(cfg)
    status = (
        f"Connected (last verified {cfg.get('validated_at')})"
        if cfg.get("validated")
        else "Configured (not yet verified; run `researchly doctor --live`)"
    )
    print(f"Provider: {provider_label(cfg['provider'])}")
    print(f"Model: {cfg.get('model')}")
    print(f"Status: {status}")
    print()
    try:
        question = input("Enter your research question:\n> ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return 130
    if not question or question.lower() in {"exit", "quit", "q"}:
        print("No research question provided.")
        return 2 if not question else 0
    try:
        logger = ConsoleLogger(sys.stdout)
        state = run_research(
            question,
            depth=str(cfg.get("depth") or "standard"),
            max_iterations=cfg.get("max_iterations"),
            logger=logger,
        )
    except KeyboardInterrupt:
        print("\nInterrupted by user.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - top-level CLI error boundary
        print(f"Research failed: {sanitize_message(exc)}", file=sys.stderr)
        return 1
    display_report(state)
    report_path = state.get("report_path")
    if report_path:
        print(f"\nReport saved: {report_path}")
    print("\n" + EXPORT_MENU)
    try:
        choice = input("Select a format: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return 0
    mapping = {"1": "markdown", "2": "pdf", "3": "bibtex", "4": "ris",
               "markdown": "markdown", "pdf": "pdf", "bibtex": "bibtex", "ris": "ris"}
    fmt = mapping.get(choice)
    if not fmt:
        return 0
    try:
        path = export_report(state, fmt)
    except ReportExportError as exc:
        print(f"Export failed: {exc}", file=sys.stderr)
        return 1
    print(f"Exported {fmt}: {path}")
    return 0


def _ask(args: argparse.Namespace) -> int:
    question = " ".join(args.question).strip()
    if not question:
        print("A research question is required.", file=sys.stderr)
        return 2
    cfg = _load_config(required=True)
    if cfg is None:
        return 2
    _apply_runtime(cfg)
    depth = args.depth if args.depth is not None else (cfg.get("depth") or None)
    max_iterations = args.max_iterations if args.max_iterations is not None else cfg.get("max_iterations")
    logger = ConsoleLogger(sys.stderr)
    try:
        state = run_research(
            question,
            depth=depth,
            out_dir=args.out,
            no_memory=args.no_memory,
            no_verify=args.no_verify,
            max_iterations=max_iterations,
            logger=logger,
        )
    except KeyboardInterrupt:
        print("Interrupted by user.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - top-level CLI error boundary
        print(f"Research failed: {sanitize_message(exc)}", file=sys.stderr)
        return 1
    exported_path = None
    if args.format:
        try:
            exported_path = str(export_report(state, args.format, out_dir=args.out))
        except ReportExportError as exc:
            print(f"Export failed: {exc}", file=sys.stderr)
            return 1
    if args.json:
        payload = {
            "run_id": state.get("run_id"),
            "status": "completed" if state.get("report") else "incomplete",
            "topic": state.get("topic"),
            "report": state.get("report"),
            "report_path": state.get("report_path"),
            "verification_counts": state.get("verification_counts"),
            "exports": state.get("exports") or {},
            "exported_path": exported_path,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(str(state.get("report") or "").rstrip())
        if state.get("report_path"):
            print(f"\nReport saved: {state.get('report_path')}", file=sys.stderr)
        if exported_path:
            print(f"Exported {args.format}: {exported_path}", file=sys.stderr)
    return 0


def _mcp() -> int:
    cfg = _load_config(required=False, quiet=True)
    if cfg is None:
        return 2
    _apply_runtime(cfg)
    try:
        import mcp_server
    except Exception as exc:  # noqa: BLE001 - report import failure cleanly
        print(f"Could not load the MCP server: {sanitize_message(exc)}", file=sys.stderr)
        return 1
    return int(mcp_server.main())


def _config_command(args: argparse.Namespace) -> int:
    action = getattr(args, "config_command", None) or "show"
    if action == "show":
        cfg = _load_config(required=False)
        if cfg is None:
            return 2
        data = config_store.sanitized_config(cfg)
        if getattr(args, "json", False):
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0
        print(f"Config file:        {data['config_path']}")
        print(f"Data directory:     {data['data_dir']}")
        print(f"Provider:           {data['provider_label']} ({data['provider']})")
        print(f"Model:              {data['model']}")
        print(f"Base URL:           {data['base_url'] or '(default)'}")
        print(f"API key env:        {data['api_key_env'] or '(provider default)'} "
              f"({'set' if data['credential_env_configured'] else 'not set'})")
        print(f"Stored credential:  {'yes' if data['credential_stored'] else 'no'}")
        print(f"Validated:          {'yes' if data['validated'] else 'no'}"
              f"{' at ' + str(data['validated_at']) if data['validated_at'] else ''}")
        print(f"Depth:              {data['depth']}")
        print(f"Max iterations:     {data['max_iterations'] if data['max_iterations'] is not None else '(depth preset)'}")
        print(f"Run database:       {data['database']}")
        print(f"Reports directory:  {data['reports_dir']}")
        print(f"Cache directory:    {data['cache_dir']}")
        print(f"Memory database:    {data['memory_db']}")
        return 0
    if action == "path":
        print(f"config: {paths.config_file()}")
        print(f"data:   {paths.data_dir()}")
        return 0
    if action == "set":
        cfg = _load_config(required=False)
        if cfg is None:
            return 2
        try:
            updated = config_store.set_value(cfg, args.key, args.value)
        except config_store.ConfigError as exc:
            print(f"Configuration error: {exc}", file=sys.stderr)
            return 2
        path = config_store.save_config(updated)
        print(f"Updated '{args.key.strip().lower()}' in {path}.")
        print("Run `researchly doctor --live` to verify the provider connection.")
        return 0
    if action == "unset":
        cfg = _load_config(required=False)
        if cfg is None:
            return 2
        try:
            updated = config_store.unset_value(cfg, args.key)
        except config_store.ConfigError as exc:
            print(f"Configuration error: {exc}", file=sys.stderr)
            return 2
        path = config_store.save_config(updated)
        print(f"Cleared '{args.key.strip().lower()}' in {path}.")
        return 0
    return 2


def _confirm_registration(prompt: str) -> bool:
    try:
        answer = input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"y", "yes"}


def _integrate(args: argparse.Namespace) -> int:
    from .integrations import claude_code, detection, opencode

    command = detection.mcp_command()
    env = detection.mcp_env()
    print("MCP launch command: " + " ".join(command))
    print("MCP environment keys: " + (", ".join(sorted(env)) or "none"))
    harnesses = {item.key: item for item in detection.detect_all()}
    targets: list[str]
    if args.harness == "opencode":
        targets = ["opencode"]
    elif args.harness == "claude":
        targets = ["claude"]
    else:
        targets = ["opencode", "claude"]
    failures = 0
    for target in targets:
        harness = harnesses.get(target)
        label = harness.label if harness else target
        if not harness or not harness.installed:
            print(f"[{label}] not detected on PATH; skipping.")
            failures += 1
            continue
        if not args.yes and not sys.stdin.isatty():
            print(f"[{label}] not confirmed (pass --yes to register non-interactively); skipping.")
            failures += 1
            continue
        if not args.yes and not _confirm_registration(
            f"Register Researchly MCP server with {label}? [y/N]: "
        ):
            print(f"[{label}] skipped.")
            continue
        if target == "opencode":
            scope = args.scope or "global"
            if scope not in {"global", "project", "local"}:
                print("[OpenCode] scope must be global or project.", file=sys.stderr)
                failures += 1
                continue
            result = opencode.register(
                "researchly",
                command=command,
                env=env,
                scope="project" if scope == "local" else scope,
                force=args.force,
                dry_run=args.dry_run,
            )
        else:
            scope = args.scope or "user"
            result = claude_code.register(
                "researchly",
                command=command,
                env=env,
                scope=scope,
                force=args.force,
                dry_run=args.dry_run,
            )
        print(f"[{label}] {result.status}: {result.message}")
        if result.backup:
            print(f"[{label}] backup: {result.backup}")
        if not result.ok:
            failures += 1
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command is None:
            return _interactive()
        if args.command == "setup":
            return run_setup(
                force=bool(args.force),
                non_interactive=bool(args.non_interactive),
                provider=args.provider,
                model=args.model,
                base_url=args.base_url,
                api_key_env=args.api_key_env,
                depth=args.depth,
                max_iterations=args.max_iterations,
            )
        if args.command == "ask":
            return _ask(args)
        if args.command == "mcp":
            return _mcp()
        if args.command == "doctor":
            from .doctor import run_doctor

            return run_doctor(live=bool(args.live))
        if args.command == "config":
            return _config_command(args)
        if args.command == "integrate":
            return _integrate(args)
        parser.print_help()
        return 2
    except KeyboardInterrupt:
        print("\nInterrupted by user.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - top-level CLI error boundary
        print(f"Error: {sanitize_message(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
