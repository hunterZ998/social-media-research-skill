#!/usr/bin/env python3
"""
Social Media Research System - Main Entry Point
===============================================

A configuration-driven social media data collection and UX research system.

Supported commands:
    status      Check WebBridge connection status
    smoke       Run smoke tests for enabled platforms
    collect     Collect raw samples from platforms
    normalize   Normalize and UX-code existing raw samples
    all         Run smoke → collect → normalize in sequence

Usage examples:
    python run.py status
    python run.py smoke --platform youtube --max-detail 3 --label pilot
    python run.py collect --platform bilibili --max-samples 5 --label pilot
    python run.py normalize --run-dir runs/20260628_143000_pilot
    python run.py all --max-samples 5 --max-detail 3 --label full_run

Author: Social Media Research System
"""

from __future__ import annotations

import argparse
import csv
import importlib
import json
import logging
import os
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

PROJECT_ROOT: Path = Path(__file__).resolve().parent
CONFIG_PATH: Path = PROJECT_ROOT / "config" / "research_config.json"
PLATFORMS_DIR: Path = PROJECT_ROOT / "platforms"
PARSERS_DIR: Path = PROJECT_ROOT / "parsers"
STORAGE_DIR: Path = PROJECT_ROOT / "storage"
RUNS_DIR: Path = PROJECT_ROOT / "runs"

# WebBridge endpoints to try (in order of preference)
WEBBRIDGE_ENDPOINTS: list[str] = [
    "http://localhost:9222/json/version",
    "http://127.0.0.1:9222/json/version",
    "http://localhost:9222/json",
    "http://127.0.0.1:9222/json",
]

VALID_PLATFORMS: list[str] = [
    "youtube", "reddit", "twitter", "bilibili",
    "zhihu", "xiaohongshu", "wechat",
]

SMOKE_CSV_HEADER: list[str] = [
    "platform", "readiness", "search_works", "detail_page_works",
    "comments_or_transcript_works", "login_required",
    "anti_bot_detected", "notes",
]

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

def _setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure root logger with consistent formatting."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    return logging.getLogger("social_media_research")


logger: logging.Logger = _setup_logging()


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class RunContext:
    """Holds runtime context for a single command execution."""

    config: dict[str, Any]
    label: str
    run_dir: Path | None = None
    results: dict[str, Any] = field(default_factory=dict)

    def ensure_run_dir(self) -> Path:
        """Create and return the run directory if not already set."""
        if self.run_dir is None:
            timestamp: str = datetime.now().strftime("%Y%m%d_%H%M%S")
            dirname: str = f"{timestamp}_{self.label}"
            self.run_dir = RUNS_DIR / dirname
        self.run_dir.mkdir(parents=True, exist_ok=True)
        return self.run_dir


# ---------------------------------------------------------------------------
# Utility functions
# ---------------------------------------------------------------------------

def load_config(path: Path | None = None) -> dict[str, Any]:
    """Load and validate the research configuration JSON.

    Args:
        path: Path to config file. Defaults to CONFIG_PATH.

    Returns:
        Parsed configuration dictionary.

    Raises:
        SystemExit: If config file is missing or invalid JSON.
    """
    config_path: Path = path or CONFIG_PATH
    logger.info("Loading configuration from %s", config_path)

    if not config_path.exists():
        logger.error("Configuration file not found: %s", config_path)
        sys.exit(1)

    try:
        with config_path.open("r", encoding="utf-8") as fh:
            config: dict[str, Any] = json.load(fh)
    except json.JSONDecodeError as exc:
        logger.error("Invalid JSON in config file: %s", exc)
        sys.exit(1)

    # Basic validation
    if "platforms" not in config:
        logger.error("Configuration missing 'platforms' section")
        sys.exit(1)

    logger.info("Configuration loaded: %s (%d platforms)",
                config.get("research_id", "unknown"),
                len(config["platforms"]))
    return config


def get_enabled_platforms(config: dict[str, Any]) -> list[str]:
    """Return a list of enabled platform names from config.

    Args:
        config: Loaded configuration dictionary.

    Returns:
        Sorted list of platform names that have enabled=True.
    """
    platforms: dict[str, Any] = config.get("platforms", {})
    enabled: list[str] = [
        name for name, cfg in platforms.items()
        if cfg.get("enabled", False)
    ]
    return sorted(enabled)


def import_platform_module(platform_name: str) -> Any:
    """Dynamically import a platform module from the platforms package.

    Args:
        platform_name: Name of the platform (e.g., 'youtube').

    Returns:
        Imported module object.

    Raises:
        SystemExit: If module cannot be imported.
    """
    module_path: str = f"platforms.{platform_name}"
    try:
        module = importlib.import_module(module_path)
        logger.debug("Imported module: %s", module_path)
        return module
    except ImportError as exc:
        logger.error("Failed to import platform module '%s': %s", platform_name, exc)
        # Return a fallback stub module so other platforms can still run
        return _create_stub_module(platform_name)


def _create_stub_module(platform_name: str) -> Any:
    """Create a stub module for platforms that fail to import.

    Returns a namespace with smoke_test and collect functions that
    return graceful failure responses.
    """
    class _StubModule:
        @staticmethod
        def smoke_test(config: dict[str, Any]) -> dict[str, Any]:
            return {
                "platform": platform_name,
                "readiness": "blocked",
                "search_works": False,
                "detail_page_works": False,
                "comments_or_transcript_works": False,
                "login_required": False,
                "anti_bot_detected": False,
                "notes": f"Module import failed for {platform_name}",
            }

        @staticmethod
        def collect(config: dict[str, Any], max_samples: int = 3) -> list[dict[str, Any]]:
            logger.warning("Collect stub called for %s (module unavailable)", platform_name)
            return []

    return _StubModule()


def check_webbridge() -> dict[str, Any]:
    """Check WebBridge / Chrome DevTools Protocol connectivity.

    Attempts to connect to multiple possible CDP endpoints and
    determines if the extension bridge is active.

    Returns:
        Status dictionary with keys: ok, extension_connected, endpoint, error.
    """
    status: dict[str, Any] = {
        "ok": False,
        "extension_connected": False,
        "endpoint": None,
        "error": None,
    }

    for endpoint in WEBBRIDGE_ENDPOINTS:
        try:
            req = urllib.request.Request(
                endpoint,
                headers={"Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data: bytes = resp.read()
                payload: dict[str, Any] = json.loads(data)

            status["ok"] = True
            status["endpoint"] = endpoint

            # Check for extension indicators in response
            if any(k in payload for k in ("Browser", "webSocketDebuggerUrl")):
                status["extension_connected"] = True
                logger.info("WebBridge connected via %s", endpoint)
                return status

        except urllib.error.URLError as exc:
            logger.debug("WebBridge not available at %s: %s", endpoint, exc)
            status["error"] = str(exc.reason) if hasattr(exc, "reason") else str(exc)
        except json.JSONDecodeError as exc:
            logger.debug("Non-JSON response from %s: %s", endpoint, exc)
            status["error"] = f"Invalid JSON response: {exc}"
        except Exception as exc:
            logger.debug("Unexpected error connecting to %s: %s", endpoint, exc)
            status["error"] = str(exc)

    logger.warning("WebBridge not reachable on any endpoint")
    return status


def write_json(path: Path, data: Any) -> None:
    """Write data to a JSON file with pretty formatting.

    Args:
        path: Output file path.
        data: Serializable data to write.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    logger.info("Written JSON: %s", path)


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    """Write rows to a CSV file.

    Args:
        path: Output file path.
        rows: List of dictionaries (each becomes a row).
        fieldnames: Ordered list of column headers.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            # Filter to only known columns
            filtered: dict[str, Any] = {
                k: row.get(k, "") for k in fieldnames
            }
            writer.writerow(filtered)
    logger.info("Written CSV: %s", path)


def write_markdown(path: Path, content: str) -> None:
    """Write markdown content to a file.

    Args:
        path: Output file path.
        content: Markdown text.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        fh.write(content)
    logger.info("Written Markdown: %s", path)


# ---------------------------------------------------------------------------
# Command implementations
# ---------------------------------------------------------------------------

def cmd_status(_args: argparse.Namespace) -> int:
    """Execute the 'status' command — check WebBridge connectivity.

    Args:
        _args: Parsed command-line arguments (unused).

    Returns:
        Exit code (0 = OK, 1 = not connected).
    """
    logger.info("=" * 50)
    logger.info("COMMAND: status")
    logger.info("=" * 50)

    status: dict[str, Any] = check_webbridge()
    print(json.dumps(status, indent=2, ensure_ascii=False))

    if status["ok"]:
        logger.info("WebBridge status: CONNECTED")
        return 0
    else:
        logger.warning("WebBridge status: NOT CONNECTED — %s", status.get("error"))
        return 1


def cmd_smoke(args: argparse.Namespace) -> int:
    """Execute the 'smoke' command — run platform smoke tests.

    Args:
        args: Parsed command-line arguments with platform, max_detail, label.

    Returns:
        Exit code (0 = all passed, 1 = some failures).
    """
    logger.info("=" * 50)
    logger.info("COMMAND: smoke")
    logger.info("=" * 50)

    config: dict[str, Any] = load_config()
    ctx: RunContext = RunContext(config=config, label=args.label)
    run_dir: Path = ctx.ensure_run_dir()

    # Determine which platforms to test
    if args.platform:
        if args.platform not in VALID_PLATFORMS:
            logger.error("Unknown platform: %s (valid: %s)",
                         args.platform, ", ".join(VALID_PLATFORMS))
            return 1
        platforms_to_test: list[str] = [args.platform]
        logger.info("Single-platform smoke test: %s", args.platform)
    else:
        platforms_to_test = get_enabled_platforms(config)
        logger.info("Multi-platform smoke test: %s", ", ".join(platforms_to_test))

    if not platforms_to_test:
        logger.warning("No platforms enabled in configuration")
        return 0

    # Run smoke tests
    results: list[dict[str, Any]] = []
    all_passed: bool = True

    for platform_name in platforms_to_test:
        logger.info("-" * 40)
        logger.info("Smoking platform: %s", platform_name)

        module = import_platform_module(platform_name)

        try:
            result: dict[str, Any] = module.smoke_test(config)
            # Merge detail level if provided
            if args.max_detail is not None:
                result["detail_level"] = args.max_detail
            results.append(result)

            readiness: str = result.get("readiness", "unknown")
            logger.info("Result: %s — readiness=%s", platform_name, readiness)

            if readiness not in ("ready", "manual_assist"):
                all_passed = False
                logger.warning("Platform %s may have issues: %s",
                               platform_name, result.get("notes", ""))

        except Exception as exc:
            logger.error("Smoke test failed for %s: %s", platform_name, exc)
            results.append({
                "platform": platform_name,
                "readiness": "blocked",
                "search_works": False,
                "detail_page_works": False,
                "comments_or_transcript_works": False,
                "login_required": False,
                "anti_bot_detected": False,
                "notes": f"Exception: {exc}",
            })
            all_passed = False

    # Write results
    csv_path: Path = run_dir / "smoke_results.csv"
    write_csv(csv_path, results, SMOKE_CSV_HEADER)

    json_path: Path = run_dir / "smoke_results.json"
    write_json(json_path, results)

    logger.info("-" * 40)
    logger.info("Smoke test complete. Results saved to %s", run_dir)
    logger.info("Platforms tested: %d | Issues: %s",
                len(results),
                "none" if all_passed else "some detected")

    return 0 if all_passed else 1


def cmd_collect(args: argparse.Namespace) -> int:
    """Execute the 'collect' command — collect raw samples from platforms.

    Args:
        args: Parsed command-line arguments with platform, max_samples, label.

    Returns:
        Exit code (0 = success).
    """
    logger.info("=" * 50)
    logger.info("COMMAND: collect")
    logger.info("=" * 50)

    config: dict[str, Any] = load_config()
    ctx: RunContext = RunContext(config=config, label=args.label)
    run_dir: Path = ctx.ensure_run_dir()

    # Determine which platforms to collect from
    if args.platform:
        if args.platform not in VALID_PLATFORMS:
            logger.error("Unknown platform: %s", args.platform)
            return 1
        platforms_to_collect: list[str] = [args.platform]
        logger.info("Single-platform collection: %s", args.platform)
    else:
        platforms_to_collect = get_enabled_platforms(config)
        logger.info("Multi-platform collection: %s", ", ".join(platforms_to_collect))

    if not platforms_to_collect:
        logger.warning("No platforms enabled in configuration")
        return 0

    max_samples: int = args.max_samples
    logger.info("Max samples per platform: %d", max_samples)

    # Collect from each platform
    all_samples: list[dict[str, Any]] = []
    platform_stats: dict[str, int] = {}

    for platform_name in platforms_to_collect:
        logger.info("-" * 40)
        logger.info("Collecting from: %s", platform_name)

        module = import_platform_module(platform_name)

        try:
            samples: list[dict[str, Any]] = module.collect(config, max_samples)
            platform_stats[platform_name] = len(samples)

            # Tag each sample with platform info
            for sample in samples:
                sample["_meta_platform"] = platform_name
                sample["_meta_collected_at"] = datetime.now().isoformat()

            all_samples.extend(samples)
            logger.info("Collected %d samples from %s", len(samples), platform_name)

        except Exception as exc:
            logger.error("Collection failed for %s: %s", platform_name, exc)
            platform_stats[platform_name] = 0

    # Save raw samples
    raw_path: Path = run_dir / "raw_samples.json"
    write_json(raw_path, all_samples)

    # Save collection stats
    stats: dict[str, Any] = {
        "run_label": args.label,
        "run_dir": str(run_dir),
        "timestamp": datetime.now().isoformat(),
        "total_samples": len(all_samples),
        "platform_stats": platform_stats,
        "platforms_attempted": platforms_to_collect,
        "max_samples_per_platform": max_samples,
    }
    stats_path: Path = run_dir / "collection_stats.json"
    write_json(stats_path, stats)

    logger.info("-" * 40)
    logger.info("Collection complete. Total samples: %d", len(all_samples))
    logger.info("Raw data saved to: %s", raw_path)
    for platform, count in platform_stats.items():
        logger.info("  %s: %d samples", platform, count)

    return 0


def cmd_normalize(args: argparse.Namespace) -> int:
    """Execute the 'normalize' command — normalize and UX-code raw samples.

    Args:
        args: Parsed command-line arguments with run_dir.

    Returns:
        Exit code (0 = success, 1 = error).
    """
    logger.info("=" * 50)
    logger.info("COMMAND: normalize")
    logger.info("=" * 50)

    if not args.run_dir:
        logger.error("--run-dir is required for normalize command")
        return 1

    run_dir: Path = Path(args.run_dir).resolve()
    if not run_dir.exists():
        logger.error("Run directory not found: %s", run_dir)
        return 1

    raw_path: Path = run_dir / "raw_samples.json"
    if not raw_path.exists():
        logger.error("raw_samples.json not found in %s", run_dir)
        return 1

    logger.info("Loading raw samples from: %s", raw_path)
    with raw_path.open("r", encoding="utf-8") as fh:
        raw_samples: list[dict[str, Any]] = json.load(fh)

    logger.info("Loaded %d raw samples", len(raw_samples))

    # ---- Step 1: Normalize ----
    logger.info("Step 1/2: Normalizing samples...")
    normalizer_module = _import_parser_module("normalizer")
    try:
        normalized: dict[str, Any] = normalizer_module.normalize(raw_samples)
        primary_samples: list[dict[str, Any]] = normalized.get("primary", [])
        supplementary_samples: list[dict[str, Any]] = normalized.get("supplementary", [])
        excluded_samples: list[dict[str, Any]] = normalized.get("excluded", [])
        logger.info("Normalization complete: %d primary, %d supplementary, %d excluded",
                    len(primary_samples), len(supplementary_samples), len(excluded_samples))
    except Exception as exc:
        logger.error("Normalization failed: %s", exc)
        logger.warning("Falling back to pass-through mode")
        primary_samples = raw_samples
        supplementary_samples = []
        excluded_samples = []

    # ---- Step 2: UX Coding ----
    logger.info("Step 2/2: UX coding primary samples...")
    ux_coder_module = _import_parser_module("ux_coder")
    try:
        coded_samples: list[dict[str, Any]] = ux_coder_module.code_ux(primary_samples)
        logger.info("UX coding complete: %d samples coded", len(coded_samples))
    except Exception as exc:
        logger.error("UX coding failed: %s", exc)
        logger.warning("Skipping UX coding, using normalized data only")
        coded_samples = primary_samples

    # ---- Save outputs ----
    logger.info("Saving normalized outputs...")

    # JSON outputs
    write_json(run_dir / "normalized_primary_samples.json", coded_samples)
    write_json(run_dir / "supplementary_samples.json", supplementary_samples)
    write_json(run_dir / "excluded_samples.json", excluded_samples)

    # CSV output (primary samples)
    if coded_samples:
        csv_path: Path = run_dir / "normalized_primary_samples.csv"
        # Derive fieldnames from all keys across samples (prioritize common ones)
        all_keys: set[str] = set()
        for s in coded_samples:
            all_keys.update(s.keys())
        priority_keys: list[str] = [
            "id", "platform", "url", "title", "content",
            "author", "published_at", "collected_at",
            "ux_theme", "sentiment", "confidence",
        ]
        fieldnames: list[str] = [k for k in priority_keys if k in all_keys]
        fieldnames += sorted(all_keys - set(fieldnames))
        write_csv(csv_path, coded_samples, fieldnames)

    # Markdown summary
    summary_md: str = _generate_run_summary(
        run_dir=run_dir,
        raw_count=len(raw_samples),
        primary_count=len(coded_samples),
        supplementary_count=len(supplementary_samples),
        excluded_count=len(excluded_samples),
    )
    write_markdown(run_dir / "run_summary.md", summary_md)

    logger.info("-" * 40)
    logger.info("Normalization complete. Outputs in: %s", run_dir)
    logger.info("  Primary:     %d samples", len(coded_samples))
    logger.info("  Supplementary: %d samples", len(supplementary_samples))
    logger.info("  Excluded:    %d samples", len(excluded_samples))

    return 0


def _import_parser_module(module_name: str) -> Any:
    """Dynamically import a parser module with fallback stub.

    Args:
        module_name: Name of the parser module (e.g., 'normalizer').

    Returns:
        Imported module or a pass-through stub.
    """
    full_name: str = f"parsers.{module_name}"
    try:
        module = importlib.import_module(full_name)
        logger.debug("Imported parser: %s", full_name)
        return module
    except ImportError:
        logger.warning("Parser module '%s' not found, using pass-through stub", full_name)
        return _create_parser_stub(module_name)


def _create_parser_stub(name: str) -> Any:
    """Create a pass-through stub for missing parser modules."""
    class _ParserStub:
        @staticmethod
        def normalize(samples: list[dict[str, Any]]) -> dict[str, Any]:
            """Pass-through normalization."""
            return {
                "primary": samples,
                "supplementary": [],
                "excluded": [],
            }

        @staticmethod
        def code_ux(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
            """Pass-through UX coding."""
            return samples

    return _ParserStub()


def _generate_run_summary(
    run_dir: Path,
    raw_count: int,
    primary_count: int,
    supplementary_count: int,
    excluded_count: int,
) -> str:
    """Generate a markdown summary report for the run.

    Args:
        run_dir: Path to the run directory.
        raw_count: Number of raw samples.
        primary_count: Number of primary (normalized + coded) samples.
        supplementary_count: Number of supplementary samples.
        excluded_count: Number of excluded samples.

    Returns:
        Markdown-formatted summary string.
    """
    now: str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines: list[str] = [
        "# Social Media Research Run Summary",
        "",
        f"**Generated:** {now}",
        f"**Run Directory:** `{run_dir}`",
        "",
        "## Sample Statistics",
        "",
        "| Stage | Count |",
        "|-------|-------|",
        f"| Raw Samples | {raw_count} |",
        f"| Primary (Normalized + Coded) | {primary_count} |",
        f"| Supplementary | {supplementary_count} |",
        f"| Excluded | {excluded_count} |",
        "",
        "## Output Files",
        "",
        "| File | Description |",
        "|------|-------------|",
        "| `raw_samples.json` | Original collected data |",
        "| `normalized_primary_samples.json` | Normalized + UX-coded primary samples |",
        "| `normalized_primary_samples.csv` | Primary samples in CSV format |",
        "| `supplementary_samples.json` | Samples kept as supplementary |",
        "| `excluded_samples.json` | Samples excluded from analysis |",
        "| `run_summary.md` | This summary file |",
        "",
        "## Notes",
        "",
        "- Primary samples are those that passed normalization and have been UX-coded.",
        "- Supplementary samples are valid but marked as lower priority.",
        "- Excluded samples failed quality checks or were duplicates.",
        "",
    ]
    return "\n".join(lines)


def cmd_all(args: argparse.Namespace) -> int:
    """Execute the 'all' command — smoke → collect → normalize pipeline.

    Args:
        args: Parsed command-line arguments.

    Returns:
        Aggregate exit code (0 = all succeeded).
    """
    logger.info("=" * 50)
    logger.info("COMMAND: all (full pipeline)")
    logger.info("=" * 50)

    exit_code: int = 0
    start_time: float = time.time()

    # ---- Phase 1: Smoke ----
    logger.info("\n{'='*20} PHASE 1/3: SMOKE {'='*20}")
    smoke_args = argparse.Namespace(
        platform=args.platform,
        max_detail=args.max_detail,
        label=args.label,
    )
    smoke_code: int = cmd_smoke(smoke_args)
    if smoke_code != 0:
        logger.warning("Smoke tests had issues, continuing anyway...")
        exit_code = 1

    # ---- Phase 2: Collect ----
    logger.info("\n{'='*20} PHASE 2/3: COLLECT {'='*20}")
    collect_args = argparse.Namespace(
        platform=args.platform,
        max_samples=args.max_samples,
        label=args.label,
    )
    collect_code: int = cmd_collect(collect_args)
    if collect_code != 0:
        logger.error("Collection phase failed")
        return 1

    # Determine run directory for normalization
    config: dict[str, Any] = load_config()
    ctx: RunContext = RunContext(config=config, label=args.label)
    run_dir: Path = ctx.ensure_run_dir()

    # ---- Phase 3: Normalize ----
    logger.info("\n{'='*20} PHASE 3/3: NORMALIZE {'='*20}")
    normalize_args = argparse.Namespace(run_dir=str(run_dir))
    norm_code: int = cmd_normalize(normalize_args)
    if norm_code != 0:
        logger.error("Normalization phase failed")
        return 1

    elapsed: float = time.time() - start_time
    logger.info("=" * 50)
    logger.info("Full pipeline complete in %.1f seconds", elapsed)
    logger.info("All outputs in: %s", run_dir)
    logger.info("=" * 50)

    return exit_code


# ---------------------------------------------------------------------------
# CLI argument parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser with subcommands.

    Returns:
        Configured ArgumentParser instance.
    """
    parser = argparse.ArgumentParser(
        prog="run.py",
        description=(
            "Social Media Research System - Configuration-driven social media "
            "data collection and UX research pipeline."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python run.py status\n"
            "  python run.py smoke --platform youtube --max-detail 3 --label pilot\n"
            "  python run.py collect --platform bilibili --max-samples 5 --label pilot\n"
            "  python run.py normalize --run-dir runs/20260628_143000_pilot\n"
            "  python run.py all --max-samples 5 --max-detail 3 --label full_run\n"
        ),
    )

    subparsers = parser.add_subparsers(
        dest="command",
        help="Available commands",
        required=True,
    )

    # --- status ---
    subparsers.add_parser(
        "status",
        help="Check WebBridge / Chrome DevTools connection",
    )

    # --- smoke ---
    smoke_parser = subparsers.add_parser(
        "smoke",
        help="Run smoke tests for enabled platforms",
    )
    smoke_parser.add_argument(
        "--platform",
        type=str,
        choices=VALID_PLATFORMS,
        default=None,
        help="Test a single platform instead of all enabled ones",
    )
    smoke_parser.add_argument(
        "--max-detail",
        type=int,
        choices=range(1, 6),
        default=None,
        metavar="N",
        help="Smoke test detail level (1=minimal, 5=verbose)",
    )
    smoke_parser.add_argument(
        "--label",
        type=str,
        default="default",
        help="Run label for output directory naming (default: default)",
    )

    # --- collect ---
    collect_parser = subparsers.add_parser(
        "collect",
        help="Collect raw samples from platforms",
    )
    collect_parser.add_argument(
        "--platform",
        type=str,
        choices=VALID_PLATFORMS,
        default=None,
        help="Collect from a single platform instead of all enabled ones",
    )
    collect_parser.add_argument(
        "--max-samples",
        type=int,
        default=3,
        metavar="N",
        help="Maximum samples per platform (default: 3)",
    )
    collect_parser.add_argument(
        "--label",
        type=str,
        default="default",
        help="Run label for output directory naming (default: default)",
    )

    # --- normalize ---
    normalize_parser = subparsers.add_parser(
        "normalize",
        help="Normalize and UX-code existing raw samples",
    )
    normalize_parser.add_argument(
        "--run-dir",
        type=str,
        required=True,
        help="Path to existing run directory containing raw_samples.json",
    )

    # --- all ---
    all_parser = subparsers.add_parser(
        "all",
        help="Run full pipeline: smoke → collect → normalize",
    )
    all_parser.add_argument(
        "--platform",
        type=str,
        choices=VALID_PLATFORMS,
        default=None,
        help="Limit to a single platform",
    )
    all_parser.add_argument(
        "--max-samples",
        type=int,
        default=3,
        metavar="N",
        help="Maximum samples per platform (default: 3)",
    )
    all_parser.add_argument(
        "--max-detail",
        type=int,
        choices=range(1, 6),
        default=None,
        metavar="N",
        help="Smoke test detail level (1=minimal, 5=verbose)",
    )
    all_parser.add_argument(
        "--label",
        type=str,
        default="default",
        help="Run label for output directory naming (default: default)",
    )

    return parser


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    """Main entry point for the CLI.

    Args:
        argv: Command-line arguments (defaults to sys.argv[1:]).

    Returns:
        Process exit code.
    """
    parser: argparse.ArgumentParser = build_parser()
    args: argparse.Namespace = parser.parse_args(argv)

    # Route to command handler
    command_map: dict[str, callable] = {
        "status": cmd_status,
        "smoke": cmd_smoke,
        "collect": cmd_collect,
        "normalize": cmd_normalize,
        "all": cmd_all,
    }

    handler = command_map[args.command]
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
