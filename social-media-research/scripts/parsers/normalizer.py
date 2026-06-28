"""
normalizer.py - 数据标准化和清洗模块

将原始样本标准化为三级分类体系：
  - primary: 主分析样本，进入最终数据集
  - supplementary: 辅助线索，相关性存疑但保留
  - excluded: 剔除样本，记录剔除原因

标准化规则:
  1. 主样本必须满足多项质量条件
  2. 辅助线索为降级保留的样本
  3. 剔除样本记录具体原因供审计
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional
from urllib.parse import urlparse

from parsers import (
    DUPLICATE_SIMILARITY_THRESHOLD,
    MIN_CONTENT_LENGTH,
    SUPPORTED_LANGUAGES,
    ContentType,
    ExclusionReason,
    NormalizationError,
    SampleTier,
    ValidationError,
    compute_text_similarity,
    detect_language,
    generate_sample_id,
    now_utc_iso,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 公共配置：可覆盖的校验规则
# ---------------------------------------------------------------------------

class NormalizerConfig:
    """标准化器配置，允许外部覆盖默认规则。"""

    min_content_length: int = MIN_CONTENT_LENGTH
    duplicate_similarity: float = DUPLICATE_SIMILARITY_THRESHOLD
    supported_languages: set[str] = set(SUPPORTED_LANGUAGES)
    # 广告/推广关键词（中文+英文）
    promotional_keywords: list[str] = [
        "优惠", "促销", "折扣", "限时", "抢购", "点击链接", "立即购买",
        "优惠券", "免费领", "扫码", "加微信", "咨询", "代购",
        "discount", "promo", "sale", "buy now", "click here", "limited time",
        "coupon", "free gift", "order now", "shop now", "subscribe",
    ]
    # 与研究主题相关的通用关键词
    # 建议从配置文件覆盖此默认值以匹配具体研究目标
    relevance_keywords: list[str] = [
        "review", "experience", "feedback", "comment", "discussion",
        "comparison", "alternative", "competitor", "tutorial", "benchmark",
        "评测", "体验", "反馈", "评论", "讨论", "对比", "替代", "竞品",
        "教程", "测评", "使用感受", "怎么样",
    ]
    # 被平台屏蔽的占位符文本特征
    blocked_patterns: list[str] = [
        "内容已删除", "评论已隐藏", "该内容不存在", "content deleted",
        "comment removed", "[deleted]", "[removed]", "此内容违规",
        "the content is not available", "this comment has been removed",
    ]


# ---------------------------------------------------------------------------
# 内部辅助函数
# ---------------------------------------------------------------------------

def _has_valid_url(url: Any) -> bool:
    """校验URL格式是否有效且可直接访问。

    仅做格式校验，不发起网络请求。

    Args:
        url: 待校验的URL值。

    Returns:
        URL格式有效返回 True，否则 False。
    """
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url)
        return bool(parsed.scheme in ("http", "https") and parsed.netloc)
    except Exception:
        return False


def _is_search_preview(content: str, source_url: str) -> bool:
    """判断内容是否来自搜索页预览（非详情页）。

    启发式规则：
    - URL包含搜索相关路径
    - 内容长度较短且无结构化特征

    Args:
        content: 内容文本。
        source_url: 来源URL。

    Returns:
        若是搜索预览则返回 True。
    """
    search_indicators = ["/search", "?q=", "&q=", "search_query", "results"]
    url_has_search = any(ind in source_url.lower() for ind in search_indicators)
    # 内容较短（<60字符）且URL含搜索特征
    return url_has_search and len(content) < 60


def _is_promotional(content: str, config: NormalizerConfig) -> bool:
    """判断内容是否为纯广告/推广。

    基于关键词匹配，若广告词密度过高或包含明确的购买引导则判定为推广。

    Args:
        content: 内容文本。
        config: 标准化配置。

    Returns:
        若是纯推广内容返回 True。
    """
    content_lower = content.lower()
    promo_count = sum(
        1 for kw in config.promotional_keywords if kw.lower() in content_lower
    )
    # 若包含3个及以上推广关键词，或内容50%以上由推广文本构成
    words = content.split()
    if not words:
        return False
    promo_ratio = promo_count / len(words) if words else 0
    return promo_count >= 3 or promo_ratio > 0.5


def _is_relevant(content: str, config: NormalizerConfig) -> bool:
    """判断内容是否与研究主题相关。

    Args:
        content: 内容文本。
        config: 标准化配置。

    Returns:
        若内容包含相关关键词返回 True。
    """
    content_lower = content.lower()
    return any(kw.lower() in content_lower for kw in config.relevance_keywords)


def _is_blocked_content(content: str, config: NormalizerConfig) -> bool:
    """判断内容是否被平台屏蔽。

    Args:
        content: 内容文本。
        config: 标准化配置。

    Returns:
        若内容匹配屏蔽占位符返回 True。
    """
    content_lower = content.lower().strip()
    return any(p.lower() in content_lower for p in config.blocked_patterns)


def _detect_content_type(raw: dict[str, Any]) -> ContentType:
    """根据原始数据推断内容类型。

    Args:
        raw: 原始样本字典。

    Returns:
        推断的内容类型枚举值。
    """
    ctype = str(raw.get("content_type", "")).lower()
    if ctype in ("comment", "reply"):
        return ContentType.COMMENT
    if ctype in ("post", "tweet", "status"):
        return ContentType.POST
    if ctype in ("review", "评分"):
        return ContentType.REVIEW
    if ctype in ("article", "blog", "文章"):
        return ContentType.ARTICLE
    if ctype in ("video_description", "description"):
        return ContentType.VIDEO_DESCRIPTION
    # 启发式推断
    title = str(raw.get("title", ""))
    if "review" in title.lower() or "评测" in title or "测评" in title:
        return ContentType.REVIEW
    if raw.get("engagement") and raw.get("replies") is not None:
        return ContentType.COMMENT
    return ContentType.UNKNOWN


def _find_duplicate(
    content: str,
    url: str,
    primary_samples: list[dict[str, Any]],
    config: NormalizerConfig,
) -> Optional[dict[str, Any]]:
    """在已有主样本中查找重复项。

    使用内容相似度和URL匹配双重检测。

    Args:
        content: 当前样本内容。
        url: 当前样本URL。
        primary_samples: 已入库的主样本列表。
        config: 标准化配置。

    Returns:
        若发现重复样本则返回该样本，否则 None。
    """
    for existing in primary_samples:
        # URL完全匹配
        if existing.get("source_url") == url and url:
            return existing
        # 内容相似度超过阈值
        existing_content = existing.get("content", "")
        sim = compute_text_similarity(content, existing_content)
        if sim >= config.duplicate_similarity:
            return existing
    return None


def _build_primary_sample(
    raw: dict[str, Any],
    index: int,
    config: NormalizerConfig,
) -> dict[str, Any]:
    """构建标准化后的主样本。

    Args:
        raw: 原始样本。
        index: 样本序号。
        config: 标准化配置。

    Returns:
        标准化后的主样本字典。
    """
    content = str(raw.get("content", raw.get("text", raw.get("body", "")))).strip()
    lang = raw.get("language") or detect_language(content)
    content_type = _detect_content_type(raw)

    engagement_raw = raw.get("engagement", {})
    engagement: dict[str, Any] = {}
    if isinstance(engagement_raw, dict):
        engagement = {
            "likes": engagement_raw.get("likes", 0) or 0,
            "replies": engagement_raw.get("replies", 0) or 0,
            "shares": engagement_raw.get("shares", 0) or 0,
        }
    else:
        engagement = {"likes": 0, "replies": 0, "shares": 0}

    return {
        "sample_id": raw.get("sample_id") or generate_sample_id(index),
        "platform": str(raw.get("platform", "unknown")).lower(),
        "source_url": str(raw.get("source_url", raw.get("url", ""))),
        "title": str(raw.get("title", "")).strip(),
        "content": content,
        "author": str(raw.get("author", raw.get("username", ""))).strip(),
        "published_at": raw.get("published_at", raw.get("date", "")),
        "collected_at": raw.get("collected_at") or now_utc_iso(),
        "engagement": engagement,
        "content_type": content_type.value,
        "language": lang,
        "ux_coding": raw.get("ux_coding", {}),
        "metadata": {
            "search_query": raw.get("search_query", raw.get("query", "")),
            "collection_batch": raw.get("collection_batch", "A"),
            "needs_manual_review": False,
            "review_reason": None,
            "blocker": None,
        },
    }


def _build_excluded_sample(
    raw: dict[str, Any],
    index: int,
    reason: ExclusionReason,
    detail: str = "",
) -> dict[str, Any]:
    """构建剔除样本记录。

    Args:
        raw: 原始样本。
        index: 样本序号。
        reason: 剔除原因枚举。
        detail: 详细说明。

    Returns:
        剔除样本记录字典。
    """
    return {
        "sample_id": generate_sample_id(index),
        "raw_data": raw,
        "exclusion_reason": reason.value,
        "exclusion_detail": detail,
        "excluded_at": now_utc_iso(),
    }


def _build_supplementary_sample(
    raw: dict[str, Any],
    index: int,
    downgrade_reason: str,
) -> dict[str, Any]:
    """构建辅助线索样本。

    Args:
        raw: 原始样本。
        index: 样本序号。
        downgrade_reason: 降级原因说明。

    Returns:
        辅助线索样本字典。
    """
    base = _build_primary_sample(raw, index, NormalizerConfig())
    base["metadata"]["is_supplementary"] = True
    base["metadata"]["downgrade_reason"] = downgrade_reason
    return base


# ---------------------------------------------------------------------------
# 核心标准化函数
# ---------------------------------------------------------------------------

def normalize(
    raw_samples: list[dict[str, Any]],
    config: Optional[NormalizerConfig] = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """将原始样本标准化为三级分类体系。

    对输入的原始样本列表进行逐条校验和分类，输出三个列表分别对应
    主分析样本、辅助线索和剔除样本。

    分类逻辑:
      1. 首先检查剔除条件（硬门槛）
      2. 然后检查降级条件（降为辅助线索）
      3. 最后通过全部校验的升级为主样本

    Args:
        raw_samples: 原始样本字典列表。
        config: 可选的自定义配置，默认使用内置规则。

    Returns:
        三元组 (primary_samples, supplementary_samples, excluded_samples)

    Raises:
        NormalizationError: 当输入数据格式严重错误时抛出。

    Example:
        >>> raw = [{"content": "视频生成效果很好...", "source_url": "https://..."}]
        >>> primary, supplementary, excluded = normalize(raw)
    """
    if not isinstance(raw_samples, list):
        raise NormalizationError(
            f"Expected list of dicts, got {type(raw_samples).__name__}"
        )

    cfg = config or NormalizerConfig()
    primary_samples: list[dict[str, Any]] = []
    supplementary_samples: list[dict[str, Any]] = []
    excluded_samples: list[dict[str, Any]] = []

    for idx, raw in enumerate(raw_samples, start=1):
        if not isinstance(raw, dict):
            logger.warning("Skipping non-dict item at index %d: %s", idx, type(raw))
            excluded_samples.append(
                _build_excluded_sample(
                    raw={"_invalid": str(raw)},
                    index=idx,
                    reason=ExclusionReason.QUALITY_TOO_LOW,
                    detail=f"Invalid data type: {type(raw).__name__}, expected dict",
                )
            )
            continue

        # ---- 提取核心字段 ----
        content = str(raw.get("content", raw.get("text", raw.get("body", "")))).strip()
        url = str(raw.get("source_url", raw.get("url", "")))

        # ---- 剔除检查（硬门槛，按优先级排序） ----

        # 1. 内容被平台屏蔽
        if _is_blocked_content(content, cfg):
            excluded_samples.append(
                _build_excluded_sample(
                    raw, idx, ExclusionReason.BLOCKED_CONTENT,
                    detail="Content matches blocked content placeholder pattern",
                )
            )
            continue

        # 2. URL无法访问/无效
        if not _has_valid_url(url):
            excluded_samples.append(
                _build_excluded_sample(
                    raw, idx, ExclusionReason.UNREACHABLE,
                    detail=f"Invalid or unreachable URL: {url!r}",
                )
            )
            continue

        # 3. 内容质量过低（太短或为空）
        if len(content) < cfg.min_content_length:
            excluded_samples.append(
                _build_excluded_sample(
                    raw, idx, ExclusionReason.QUALITY_TOO_LOW,
                    detail=f"Content too short ({len(content)} chars, min={cfg.min_content_length})",
                )
            )
            continue

        # 4. 纯广告/推广
        if _is_promotional(content, cfg):
            excluded_samples.append(
                _build_excluded_sample(
                    raw, idx, ExclusionReason.PROMOTIONAL,
                    detail="Content identified as promotional material",
                )
            )
            continue

        # 5. 与研究主题无关
        if not _is_relevant(content, cfg):
            excluded_samples.append(
                _build_excluded_sample(
                    raw, idx, ExclusionReason.IRRELEVANT,
                    detail="Content does not match relevance keywords for AI video research",
                )
            )
            continue

        # 6. 重复检测
        dup = _find_duplicate(content, url, primary_samples, cfg)
        if dup is not None:
            sim = compute_text_similarity(content, dup.get("content", ""))
            excluded_samples.append(
                _build_excluded_sample(
                    raw, idx, ExclusionReason.DUPLICATE,
                    detail=f"Duplicate of {dup.get('sample_id', '?')} (similarity={sim:.2f})",
                )
            )
            continue

        # ---- 降级检查（辅助线索） ----

        # 搜索页预览降级
        if _is_search_preview(content, url):
            supplementary_samples.append(
                _build_supplementary_sample(
                    raw, idx,
                    downgrade_reason="Search page preview (not detail page)",
                )
            )
            continue

        # 语言不可识别降级
        lang = raw.get("language") or detect_language(content)
        if lang not in cfg.supported_languages:
            supplementary_samples.append(
                _build_supplementary_sample(
                    raw, idx,
                    downgrade_reason=f"Unsupported language: {lang}",
                )
            )
            continue

        # 内容相关性存疑（含相关词但置信度低）
        relevance_hits = sum(
            1 for kw in cfg.relevance_keywords if kw.lower() in content.lower()
        )
        if relevance_hits < 2 and len(content) < 100:
            supplementary_samples.append(
                _build_supplementary_sample(
                    raw, idx,
                    downgrade_reason=f"Low relevance confidence ({relevance_hits} keyword hits)",
                )
            )
            continue

        # ---- 通过全部校验，升级为主样本 ----
        primary = _build_primary_sample(raw, idx, cfg)
        primary_samples.append(primary)

    logger.info(
        "Normalization complete: %d primary, %d supplementary, %d excluded "
        "(from %d raw)",
        len(primary_samples),
        len(supplementary_samples),
        len(excluded_samples),
        len(raw_samples),
    )
    return primary_samples, supplementary_samples, excluded_samples


def quick_validate(sample: dict[str, Any]) -> list[str]:
    """快速校验单条样本，返回问题列表。

    用于人工审核前的自动化预检。

    Args:
        sample: 待校验的样本字典。

    Returns:
        问题描述列表，空列表表示无问题。
    """
    issues: list[str] = []
    required_fields = ["sample_id", "platform", "source_url", "content"]
    for field in required_fields:
        if field not in sample or not sample[field]:
            issues.append(f"Missing or empty required field: {field}")

    content = str(sample.get("content", ""))
    if len(content) < MIN_CONTENT_LENGTH:
        issues.append(f"Content too short: {len(content)} chars")

    url = str(sample.get("source_url", ""))
    if not url.startswith(("http://", "https://")):
        issues.append(f"Invalid source_url: {url!r}")

    ux = sample.get("ux_coding", {})
    if ux:
        if ux.get("confidence", 0) < 0.3:
            issues.append(f"UX confidence too low: {ux.get('confidence')}")
        if not ux.get("evidence_quote"):
            issues.append("Missing evidence_quote in ux_coding")

    return issues


__all__ = [
    "normalize",
    "quick_validate",
    "NormalizerConfig",
]
