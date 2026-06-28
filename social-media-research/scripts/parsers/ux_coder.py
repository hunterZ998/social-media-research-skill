"""
ux_coder.py - UX编码模块

对样本进行主题归类和情感分析，生成结构化UX编码结果。

编码维度:
  - primary_theme: 主要UX主题
  - sentiment: 情感倾向
  - confidence: 编码置信度
  - evidence_quote: 支持编码的文本证据
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from parsers import (
    SENTIMENT_KEYWORDS,
    THEME_KEYWORDS,
    UX_THEMES,
    UXCodingError,
    Sentiment,
    truncate_text,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 内部辅助函数
# ---------------------------------------------------------------------------

def _score_themes(content: str) -> dict[str, int]:
    """对内容按主题进行关键词命中评分。

    每个主题单独统计关键词出现次数，作为主题匹配分数。

    Args:
        content: 样本内容文本。

    Returns:
        主题 -> 分数 的字典。
    """
    content_lower = content.lower()
    scores: dict[str, int] = {}
    for theme, keywords in THEME_KEYWORDS.items():
        hit_count = sum(1 for kw in keywords if kw.lower() in content_lower)
        if hit_count > 0:
            scores[theme] = hit_count
    return scores


def _detect_sentiment(content: str) -> tuple[Sentiment, float]:
    """基于关键词匹配进行情感分析。

    统计正面和负面关键词命中数，根据比例判定情感倾向。

    规则:
      - 仅正面命中 -> positive
      - 仅负面命中 -> negative
      - 正负面均有命中 -> mixed
      - 均无命中 -> neutral

    Args:
        content: 样本内容文本。

    Returns:
        元组 (情感枚举, 置信度[0.0~1.0])。
    """
    content_lower = content.lower()

    pos_hits = sum(
        1 for kw in SENTIMENT_KEYWORDS["positive"] if kw.lower() in content_lower
    )
    neg_hits = sum(
        1 for kw in SENTIMENT_KEYWORDS["negative"] if kw.lower() in content_lower
    )

    if pos_hits > 0 and neg_hits > 0:
        # mixed：取较大的一方作为主导情感，置信度基于差值
        dominant = Sentiment.POSITIVE if pos_hits > neg_hits else Sentiment.NEGATIVE
        diff = abs(pos_hits - neg_hits)
        total = pos_hits + neg_hits
        confidence = 0.4 + min(0.4, diff / total * 0.4) if total > 0 else 0.4
        return Sentiment.MIXED, round(confidence, 3)

    if pos_hits > 0:
        confidence = min(0.95, 0.5 + pos_hits * 0.1)
        return Sentiment.POSITIVE, round(confidence, 3)

    if neg_hits > 0:
        confidence = min(0.95, 0.5 + neg_hits * 0.1)
        return Sentiment.NEGATIVE, round(confidence, 3)

    # 无情感关键词命中 -> neutral，但可以根据内容长度给基础置信度
    return Sentiment.NEUTRAL, 0.5


def _extract_evidence_quote(
    content: str,
    theme: str,
    sentiment: Sentiment,
    max_length: int = 100,
) -> str:
    """提取支持编码判断的直接文本证据。

    尝试从内容中提取包含主题关键词或情感关键词的句子片段。

    Args:
        content: 完整内容文本。
        theme: 判定的主要主题。
        sentiment: 判定的情感倾向。
        max_length: 引用最大长度。

    Returns:
        不超过max_length字的文本引用。
    """
    if not content:
        return ""

    # 合并相关关键词
    relevant_keywords: set[str] = set()
    if theme in THEME_KEYWORDS:
        relevant_keywords.update(THEME_KEYWORDS[theme])
    if sentiment != Sentiment.NEUTRAL:
        relevant_keywords.update(SENTIMENT_KEYWORDS.get(sentiment.value, []))

    # 按句子拆分（支持中英文标点）
    sentences = re.split(r"[。！？\.\!\?\n]+", content)
    sentences = [s.strip() for s in sentences if s.strip()]

    # 优先找包含主题关键词的句子
    for sentence in sentences:
        sentence_lower = sentence.lower()
        if any(kw.lower() in sentence_lower for kw in relevant_keywords):
            return truncate_text(sentence, max_length)

    #  fallback：返回开头片段
    return truncate_text(content, max_length)


import re  # noqa: E402 - 模块顶部已导入，此处保留以备修改


def _calculate_confidence(
    theme_scores: dict[str, int],
    primary_theme: str,
    sentiment: Sentiment,
    sentiment_confidence: float,
) -> float:
    """综合计算UX编码的整体置信度。

    基于主题区分度和情感分析置信度加权计算。

    Args:
        theme_scores: 各主题评分。
        primary_theme: 主要主题。
        sentiment: 情感倾向。
        sentiment_confidence: 情感分析置信度。

    Returns:
        0.0 ~ 1.0 的综合置信度。
    """
    # 主题区分度：最高分 vs 次高分的差距
    if not theme_scores:
        theme_confidence = 0.3  # 无主题匹配，低置信度
    else:
        sorted_scores = sorted(theme_scores.values(), reverse=True)
        max_score = sorted_scores[0]
        second_score = sorted_scores[1] if len(sorted_scores) > 1 else 0

        if max_score == 0:
            theme_confidence = 0.3
        else:
            # 区分度越高置信度越高
            ratio = (max_score - second_score) / max_score
            theme_confidence = 0.4 + ratio * 0.4 + min(0.2, max_score * 0.05)
            theme_confidence = min(0.95, theme_confidence)

    # 综合：主题置信度和情感置信度各50%
    combined = (theme_confidence + sentiment_confidence) / 2
    return round(min(0.95, max(0.1, combined)), 3)


# ---------------------------------------------------------------------------
# 核心编码函数
# ---------------------------------------------------------------------------

def code_ux(
    samples: list[dict[str, Any]],
    fallback_theme: str = "overall_satisfaction",
) -> list[dict[str, Any]]:
    """对每个样本进行UX编码。

    编码维度:
      - primary_theme: 主要UX主题（基于关键词匹配）
      - sentiment: 情感倾向（positive/negative/neutral/mixed）
      - confidence: 编码置信度（0.0~1.0）
      - evidence_quote: 支持编码的直接文本引用

    Args:
        samples: 待编码的样本列表。
        fallback_theme: 当无法匹配任何主题时的回退主题。

    Returns:
        添加了 ux_coding 字段的样本列表（原地修改并返回）。

    Raises:
        UXCodingError: 当输入数据格式错误时抛出。

    Example:
        >>> samples = [{"content": "产品响应速度很快，结果也很稳定..."}]
        >>> coded = code_ux(samples)
        >>> coded[0]["ux_coding"]["primary_theme"]
        'speed_responsiveness'
    """
    if not isinstance(samples, list):
        raise UXCodingError(f"Expected list, got {type(samples).__name__}")

    if fallback_theme not in UX_THEMES:
        logger.warning(
            "fallback_theme '%s' not in UX_THEMES, using 'overall_satisfaction'",
            fallback_theme,
        )
        fallback_theme = "overall_satisfaction"

    coded_count = 0
    skipped_count = 0

    for sample in samples:
        if not isinstance(sample, dict):
            logger.warning("Skipping non-dict sample: %s", type(sample))
            skipped_count += 1
            continue

        content = str(sample.get("content", "")).strip()
        if not content:
            logger.warning("Skipping sample with empty content: %s", sample.get("sample_id"))
            sample["ux_coding"] = {
                "primary_theme": fallback_theme,
                "sentiment": Sentiment.NEUTRAL.value,
                "confidence": 0.1,
                "evidence_quote": "",
            }
            skipped_count += 1
            continue

        # 1. 主题评分
        theme_scores = _score_themes(content)
        if theme_scores:
            primary_theme = max(theme_scores, key=theme_scores.get)  # type: ignore[arg-type]
        else:
            primary_theme = fallback_theme
            theme_scores = {fallback_theme: 0}

        # 2. 情感分析
        sentiment, sentiment_confidence = _detect_sentiment(content)

        # 3. 提取证据引用
        evidence = _extract_evidence_quote(content, primary_theme, sentiment)

        # 4. 综合置信度
        confidence = _calculate_confidence(
            theme_scores, primary_theme, sentiment, sentiment_confidence
        )

        # 5. 写入样本
        sample["ux_coding"] = {
            "primary_theme": primary_theme,
            "sentiment": sentiment.value,
            "confidence": confidence,
            "evidence_quote": evidence,
        }
        coded_count += 1

    logger.info(
        "UX coding complete: %d coded, %d skipped (from %d samples)",
        coded_count,
        skipped_count,
        len(samples),
    )
    return samples


def code_ux_single(
    content: str,
    fallback_theme: str = "overall_satisfaction",
) -> dict[str, Any]:
    """对单条文本进行UX编码。

    适用于快速测试和批量处理中的单条调用。

    Args:
        content: 待编码的文本内容。
        fallback_theme: 回退主题。

    Returns:
        UX编码结果字典。

    Example:
        >>> result = code_ux_single("使用效果非常稳定，操作简单！")
        >>> result["primary_theme"]
        'performance_quality'
        >>> result["sentiment"]
        'positive'
    """
    if not content or not isinstance(content, str):
        return {
            "primary_theme": fallback_theme,
            "sentiment": Sentiment.NEUTRAL.value,
            "confidence": 0.1,
            "evidence_quote": "",
        }

    if fallback_theme not in UX_THEMES:
        fallback_theme = "overall_satisfaction"

    # 主题评分
    theme_scores = _score_themes(content)
    if theme_scores:
        primary_theme = max(theme_scores, key=theme_scores.get)  # type: ignore[arg-type]
    else:
        primary_theme = fallback_theme
        theme_scores = {fallback_theme: 0}

    # 情感分析
    sentiment, sentiment_confidence = _detect_sentiment(content)

    # 证据引用
    evidence = _extract_evidence_quote(content, primary_theme, sentiment)

    # 置信度
    confidence = _calculate_confidence(
        theme_scores, primary_theme, sentiment, sentiment_confidence
    )

    return {
        "primary_theme": primary_theme,
        "sentiment": sentiment.value,
        "confidence": confidence,
        "evidence_quote": evidence,
    }


# ---------------------------------------------------------------------------
# 批量统计工具
# ---------------------------------------------------------------------------

def summarize_coding(
    samples: list[dict[str, Any]],
) -> dict[str, Any]:
    """统计UX编码结果的分布情况。

    用于生成编码质量报告和数据概览。

    Args:
        samples: 已编码的样本列表。

    Returns:
        统计结果字典，包含主题分布、情感分布和置信度统计。
    """
    theme_counts: dict[str, int] = {}
    sentiment_counts: dict[str, int] = {}
    confidence_values: list[float] = []

    for sample in samples:
        ux = sample.get("ux_coding", {})
        if not ux:
            continue

        theme = ux.get("primary_theme", "unknown")
        theme_counts[theme] = theme_counts.get(theme, 0) + 1

        sentiment = ux.get("sentiment", "unknown")
        sentiment_counts[sentiment] = sentiment_counts.get(sentiment, 0) + 1

        conf = ux.get("confidence")
        if isinstance(conf, (int, float)):
            confidence_values.append(float(conf))

    total = len(confidence_values)
    avg_confidence = sum(confidence_values) / total if total > 0 else 0.0

    return {
        "total_coded": total,
        "theme_distribution": theme_counts,
        "sentiment_distribution": sentiment_counts,
        "confidence": {
            "average": round(avg_confidence, 3),
            "min": round(min(confidence_values), 3) if confidence_values else 0.0,
            "max": round(max(confidence_values), 3) if confidence_values else 0.0,
        },
    }


__all__ = [
    "code_ux",
    "code_ux_single",
    "summarize_coding",
]
