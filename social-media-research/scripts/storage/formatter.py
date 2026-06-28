"""
formatter.py - 输出格式化模块

支持多种输出格式：
  - JSON: 结构化数据，支持中文（ensure_ascii=False）
  - CSV: 扁平化嵌套字典，便于表格分析
  - Markdown: 人类可读的表格和链接格式

同时提供运行报告生成工具：
  - generate_run_summary: 生成 run_summary.md
  - generate_smoke_results: 生成 smoke_results.csv
"""

from __future__ import annotations

import csv
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from parsers import flatten_dict, now_utc_iso, truncate_text

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# JSON 输出
# ---------------------------------------------------------------------------

def write_json(
    samples: list[dict[str, Any]],
    filepath: Path,
    indent: int = 2,
) -> None:
    """将样本列表写入JSON文件。

    使用 ensure_ascii=False 保证中文字符可读。

    Args:
        samples: 样本字典列表。
        filepath: 输出文件路径（.json）。
        indent: 缩进空格数，默认2。

    Raises:
        OSError: 文件写入失败时抛出。
        TypeError: 数据不可JSON序列化时抛出。

    Example:
        >>> write_json(samples, Path("output/data.json"))
    """
    filepath = Path(filepath)
    filepath.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "meta": {
            "created_at": now_utc_iso(),
            "count": len(samples),
            "format": "json",
        },
        "samples": samples,
    }

    with filepath.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=indent, default=str)

    logger.info("Written JSON: %s (%d samples)", filepath, len(samples))


# ---------------------------------------------------------------------------
# CSV 输出
# ---------------------------------------------------------------------------

def write_csv(
    samples: list[dict[str, Any]],
    filepath: Path,
    flatten: bool = True,
    sep: str = "_",
) -> None:
    """将样本列表写入CSV文件。

    自动扁平化嵌套字典（如 engagement.likes -> engagement_likes）。
    对列表/复杂嵌套对象使用JSON字符串表示。

    Args:
        samples: 样本字典列表。
        filepath: 输出文件路径（.csv）。
        flatten: 是否扁平化嵌套字典，默认 True。
        sep: 扁平化键名分隔符。

    Raises:
        OSError: 文件写入失败时抛出。
        ValueError: 样本列表为空时抛出。

    Example:
        >>> write_csv(samples, Path("output/data.csv"))
    """
    filepath = Path(filepath)
    filepath.parent.mkdir(parents=True, exist_ok=True)

    if not samples:
        raise ValueError("Cannot write empty samples to CSV")

    # 扁平化处理
    processed: list[dict[str, Any]] = []
    for sample in samples:
        if flatten and isinstance(sample, dict):
            flat = flatten_dict(sample, sep=sep)
            # 将剩余嵌套对象转为JSON字符串
            for k, v in list(flat.items()):
                if isinstance(v, (list, dict, set)):
                    flat[k] = json.dumps(v, ensure_ascii=False, default=str)
            processed.append(flat)
        else:
            processed.append(sample)

    # 收集所有字段名（保持首次出现的顺序）
    fieldnames: list[str] = []
    seen: set[str] = set()
    for row in processed:
        for key in row.keys():
            if key not in seen:
                seen.add(key)
                fieldnames.append(key)

    with filepath.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(processed)

    logger.info("Written CSV: %s (%d rows, %d cols)", filepath, len(processed), len(fieldnames))


# ---------------------------------------------------------------------------
# Markdown 输出
# ---------------------------------------------------------------------------

def write_md(
    samples: list[dict[str, Any]],
    filepath: Path,
    title: str = "Samples",
    max_content_length: int = 200,
) -> None:
    """将样本列表写入Markdown文件。

    生成包含表格、链接和格式化内容的人类可读文档。

    Args:
        samples: 样本字典列表。
        filepath: 输出文件路径（.md）。
        title: Markdown文档标题。
        max_content_length: 内容最大显示长度。

    Raises:
        OSError: 文件写入失败时抛出。

    Example:
        >>> write_md(samples, Path("output/report.md"), title="Research Samples")
    """
    filepath = Path(filepath)
    filepath.parent.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    lines.append(f"# {title}")
    lines.append("")
    lines.append(f"- **Generated**: {now_utc_iso()}")
    lines.append(f"- **Total Samples**: {len(samples)}")
    lines.append("")

    # 概览表格
    if samples:
        lines.append("## Overview")
        lines.append("")
        lines.append("| # | ID | Platform | Type | Language | Theme | Sentiment | Confidence |")
        lines.append("|---|----|----------|------|----------|-------|-----------|------------|")

        for idx, sample in enumerate(samples, 1):
            sid = sample.get("sample_id", f"#{idx}")
            platform = sample.get("platform", "?")
            ctype = sample.get("content_type", "?")
            lang = sample.get("language", "?")
            ux = sample.get("ux_coding", {})
            theme = ux.get("primary_theme", "?") if ux else "?"
            sentiment = ux.get("sentiment", "?") if ux else "?"
            conf = ux.get("confidence", "?") if ux else "?"
            lines.append(
                f"| {idx} | {sid} | {platform} | {ctype} | {lang} | "
                f"{theme} | {sentiment} | {conf} |"
            )
        lines.append("")

    # 详细内容
    for idx, sample in enumerate(samples, 1):
        sid = sample.get("sample_id", f"#{idx}")
        lines.append(f"## {idx}. {sid}")
        lines.append("")

        # 元信息
        url = sample.get("source_url", "")
        title_text = sample.get("title", "")
        if title_text:
            lines.append(f"**Title**: {title_text}")
        if url:
            lines.append(f"**Source**: [{url}]({url})")
        lines.append(f"**Platform**: {sample.get('platform', '?')}")
        lines.append(f"**Author**: {sample.get('author', 'N/A')}")
        lines.append(f"**Published**: {sample.get('published_at', 'N/A')}")
        lines.append(f"**Type**: {sample.get('content_type', '?')} | **Lang**: {sample.get('language', '?')}")
        lines.append("")

        # Engagement
        engagement = sample.get("engagement", {})
        if engagement:
            likes = engagement.get("likes", 0)
            replies = engagement.get("replies", 0)
            shares = engagement.get("shares", 0)
            lines.append(f"Likes: {likes} | Replies: {replies} | Shares: {shares}")
            lines.append("")

        # Content
        content = str(sample.get("content", ""))
        if content:
            display_content = truncate_text(content, max_content_length)
            lines.append("**Content**:")
            lines.append(f"> {display_content}")
            lines.append("")

        # UX Coding
        ux = sample.get("ux_coding", {})
        if ux:
            lines.append("**UX Coding**:")
            lines.append(f"- Theme: `{ux.get('primary_theme', '?')}`")
            lines.append(f"- Sentiment: `{ux.get('sentiment', '?')}`")
            lines.append(f"- Confidence: `{ux.get('confidence', '?')}`")
            evidence = ux.get("evidence_quote", "")
            if evidence:
                lines.append(f'- Evidence: "{evidence}"')
            lines.append("")

        # Metadata
        metadata = sample.get("metadata", {})
        if metadata:
            lines.append("**Metadata**:")
            for k, v in metadata.items():
                if v is not None and v != "":
                    lines.append(f"- {k}: {v}")
            lines.append("")

        lines.append("---")
        lines.append("")

    filepath.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Written Markdown: %s (%d samples)", filepath, len(samples))


# ---------------------------------------------------------------------------
# 运行报告生成
# ---------------------------------------------------------------------------

def generate_run_summary(
    run_id: str,
    config_path: str,
    platforms: list[str],
    max_samples: int,
    results: dict[str, dict[str, Any]],
    blockers: list[dict[str, Any]],
    manual_review_queue: list[dict[str, Any]],
    output_dir: Path,
) -> Path:
    """生成 run_summary.md 运行报告。

    报告包含各平台采集结果统计、阻塞问题、人工审核队列等信息。

    Args:
        run_id: 运行ID（时间戳_标签格式）。
        config_path: 配置文件路径。
        platforms: 采集平台列表。
        max_samples: 每平台最大样本数。
        results: 各平台采集结果统计。
            格式: {platform: {"primary": n, "supplementary": n, "excluded": n, "status": str}}
        blockers: 阻塞问题列表。
            格式: [{"platform": str, "description": str, "timestamp": str}]
        manual_review_queue: 人工审核队列。
            格式: [{"sample_id": str, "reason": str}]
        output_dir: 输出目录。

    Returns:
        生成的报告文件路径。

    Example:
        >>> results = {
        ...     "youtube": {"primary": 50, "supplementary": 10, "excluded": 5, "status": "completed"},
        ... }
        >>> path = generate_run_summary(
        ...     run_id="20260115_001",
        ...     config_path="config.yaml",
        ...     platforms=["youtube"],
        ...     max_samples=100,
        ...     results=results,
        ...     blockers=[],
        ...     manual_review_queue=[],
        ...     output_dir=Path("output"),
        ... )
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    filepath = output_dir / "run_summary.md"

    # 统计汇总
    total_primary = sum(r.get("primary", 0) for r in results.values())
    total_supplementary = sum(r.get("supplementary", 0) for r in results.values())
    total_excluded = sum(r.get("excluded", 0) for r in results.values())

    lines: list[str] = []
    lines.append("# Run Summary")
    lines.append("")
    lines.append("## Run Metadata")
    lines.append("")
    lines.append(f"- **Run ID**: {run_id}")
    lines.append(f"- **Config**: {config_path}")
    lines.append(f"- **Platforms**: {', '.join(platforms)}")
    lines.append(f"- **Max Samples / Platform**: {max_samples}")
    lines.append(f"- **Generated At**: {now_utc_iso()}")
    lines.append("")

    # 结果表格
    lines.append("## Results by Platform")
    lines.append("")
    lines.append("| Platform | Primary | Supplementary | Excluded | Status |")
    lines.append("|----------|---------|---------------|----------|--------|")
    for platform in sorted(results.keys()):
        r = results[platform]
        lines.append(
            f"| {platform} | {r.get('primary', 0)} | "
            f"{r.get('supplementary', 0)} | {r.get('excluded', 0)} | "
            f"{r.get('status', 'unknown')} |"
        )
    lines.append("")

    # 总计
    lines.append("## Totals")
    lines.append("")
    lines.append(f"- **Total Primary Samples**: {total_primary}")
    lines.append(f"- **Total Supplementary Samples**: {total_supplementary}")
    lines.append(f"- **Total Excluded Samples**: {total_excluded}")
    lines.append(f"- **Grand Total Processed**: {total_primary + total_supplementary + total_excluded}")
    lines.append("")

    # 阻塞问题
    lines.append("## Blockers")
    lines.append("")
    if blockers:
        for blocker in blockers:
            platform = blocker.get("platform", "unknown")
            desc = blocker.get("description", "No description")
            ts = blocker.get("timestamp", "N/A")
            lines.append(f"- **{platform}** ({ts}): {desc}")
    else:
        lines.append("No blockers recorded.")
    lines.append("")

    # 人工审核队列
    lines.append("## Manual Review Queue")
    lines.append("")
    if manual_review_queue:
        lines.append("| Sample ID | Reason |")
        lines.append("|-----------|--------|")
        for item in manual_review_queue:
            sid = item.get("sample_id", "?")
            reason = item.get("reason", "No reason given")
            lines.append(f"| {sid} | {reason} |")
    else:
        lines.append("No items in manual review queue.")
    lines.append("")

    # 输出文件索引
    lines.append("## Output Files")
    lines.append("")
    lines.append("| File | Description |")
    lines.append("|------|-------------|")
    lines.append(f"| `normalized_primary_samples.json` | 标准化主样本（JSON） |")
    lines.append(f"| `normalized_primary_samples.csv` | 标准化主样本（CSV） |")
    lines.append(f"| `normalized_primary_samples.md` | 标准化主样本（Markdown） |")
    lines.append(f"| `supplementary_samples.json` | 辅助线索样本 |")
    lines.append(f"| `excluded_samples.json` | 剔除样本记录 |")
    lines.append(f"| `run_summary.md` | 本运行报告 |")
    lines.append("")

    # Notes
    lines.append("## Notes")
    lines.append("")
    lines.append("- Primary samples have passed all validation rules and are ready for analysis.")
    lines.append("- Supplementary samples may need additional review before inclusion.")
    lines.append("- Excluded samples are preserved for audit trail and debugging.")
    lines.append("")

    filepath.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Written run summary: %s", filepath)
    return filepath


# ---------------------------------------------------------------------------
# Smoke Results 生成
# ---------------------------------------------------------------------------

def generate_smoke_results(
    results: list[dict[str, Any]],
    output_path: Path,
) -> None:
    """生成 smoke_results.csv 文件。

    Smoke test 结果用于快速验证系统各模块是否正常运作。

    Args:
        results: Smoke test结果列表。
            每条记录应包含: module, test_name, status, duration_ms, message
        output_path: 输出文件路径。

    Example:
        >>> results = [
        ...     {"module": "normalizer", "test_name": "test_basic", "status": "PASS", "duration_ms": 120, "message": ""},
        ... ]
        >>> generate_smoke_results(results, Path("output/smoke_results.csv"))
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = ["module", "test_name", "status", "duration_ms", "message", "timestamp"]

    with output_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in results:
            # 确保每行都有所有字段
            record = {k: row.get(k, "") for k in fieldnames}
            if not record.get("timestamp"):
                record["timestamp"] = now_utc_iso()
            writer.writerow(record)

    logger.info("Written smoke results: %s (%d rows)", output_path, len(results))


# ---------------------------------------------------------------------------
# 辅助工具：统一批量导出
# ---------------------------------------------------------------------------

def export_all_formats(
    samples: list[dict[str, Any]],
    output_dir: Path,
    basename: str = "samples",
    title: str = "Samples",
) -> dict[str, Path]:
    """一次性导出所有三种格式（JSON/CSV/Markdown）。

    Args:
        samples: 样本列表。
        output_dir: 输出目录。
        basename: 文件基础名（不含扩展名）。
        title: Markdown标题。

    Returns:
        格式名 -> 文件路径 的映射字典。

    Example:
        >>> paths = export_all_formats(samples, Path("output"), basename="primary")
        >>> paths["json"]
        PosixPath('output/primary.json')
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    paths: dict[str, Path] = {}

    json_path = output_dir / f"{basename}.json"
    write_json(samples, json_path)
    paths["json"] = json_path

    csv_path = output_dir / f"{basename}.csv"
    write_csv(samples, csv_path)
    paths["csv"] = csv_path

    md_path = output_dir / f"{basename}.md"
    write_md(samples, md_path, title=title)
    paths["md"] = md_path

    logger.info("Exported all formats to %s: %s", output_dir, list(paths.keys()))
    return paths


__all__ = [
    "write_json",
    "write_csv",
    "write_md",
    "generate_run_summary",
    "generate_smoke_results",
    "export_all_formats",
]
