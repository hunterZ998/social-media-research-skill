"""
parsers 包 - 数据解析和UX编码模块

提供数据标准化、清洗、主题归类和情感分析功能。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional, Union


# ---------------------------------------------------------------------------
# 自定义异常
# ---------------------------------------------------------------------------

class ValidationError(Exception):
    """数据验证失败时抛出。"""

    def __init__(self, message: str, field: Optional[str] = None) -> None:
        self.field = field
        super().__init__(f"[ValidationError{'@' + field if field else ''}] {message}")


class NormalizationError(Exception):
    """标准化过程中出现不可恢复错误时抛出。"""
    pass


class UXCodingError(Exception):
    """UX编码过程中出现错误时抛出。"""
    pass


# ---------------------------------------------------------------------------
# 枚举类型定义
# ---------------------------------------------------------------------------

class Sentiment(str, Enum):
    """情感分析结果枚举。"""
    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"
    MIXED = "mixed"


class ContentType(str, Enum):
    """内容类型枚举。"""
    COMMENT = "comment"
    POST = "post"
    REVIEW = "review"
    ARTICLE = "article"
    VIDEO_DESCRIPTION = "video_description"
    UNKNOWN = "unknown"


class ExclusionReason(str, Enum):
    """样本剔除原因枚举。"""
    IRRELEVANT = "irrelevant"
    PROMOTIONAL = "promotional"
    BLOCKED_CONTENT = "blocked_content"
    UNREACHABLE = "unreachable"
    DUPLICATE = "duplicate"
    QUALITY_TOO_LOW = "quality_too_low"


class SampleTier(str, Enum):
    """样本分级枚举。"""
    PRIMARY = "primary"
    SUPPLEMENTARY = "supplementary"
    EXCLUDED = "excluded"


# ---------------------------------------------------------------------------
# 配置常量
# ---------------------------------------------------------------------------

# UX主题列表
UX_THEMES: list[str] = [
    "performance_quality",    # 性能/质量（稳定性、结果质量、可靠性）
    "ease_of_use",            # 易用性（上手难度、操作流程）
    "speed_responsiveness",   # 速度/响应
    "accuracy_precision",     # 准确性/匹配度
    "comparison_product_competitor",  # 产品与竞品对比
    "comparison_product_alternative",   # 产品与替代方案对比
    "pricing_value",          # 价格/性价比
    "feature_richness",       # 功能丰富度
    "ui_ux_design",           # 界面/交互设计
    "overall_satisfaction",   # 总体满意度
    "use_case_specific",      # 特定使用场景
    "technical_issue",        # 技术问题/故障
    "customer_support",       # 客服/支持/服务
]

# 情感关键词词典
SENTIMENT_KEYWORDS: dict[str, list[str]] = {
    "positive": [
        "好", "棒", "优秀", "great", "amazing", "love", "best", "excellent",
        "awesome", "fantastic", "perfect", "wonderful", "good", "nice", "like",
        "喜欢", "满意", "推荐", "赞", "强", "值得", "惊喜", "超预期",
        "smooth", "fast", "clear", "beautiful", "impressive", "love it",
        "well done", "high quality", "top notch", "outstanding",
    ],
    "negative": [
        "差", "糟糕", "bad", "terrible", "worst", "hate", "disappointing",
        "awful", "horrible", "poor", "slow", "laggy", "buggy", "broken",
        "useless", "waste", "fail", "error", "crash", "讨厌", "失望",
        "垃圾", "烂", "坑", "贵", "不值", "卡顿", "模糊", "问题",
        "bug", "not working", "doesn't work", "frustrating", "annoying",
        "difficult", "complicated", "confusing", "limited", "restrictive",
    ],
}

# 主题关键词映射
THEME_KEYWORDS: dict[str, list[str]] = {
    "performance_quality": [
        "质量", "效果", "稳定", "可靠", "清晰", "准确", "流畅", "卡顿",
        "quality", "performance", "stable", "reliable", "smooth",
        "result quality", "output quality", "accuracy", "precision",
        "效果好", "效果差", "稳定性", "性能", "表现",
    ],
    "ease_of_use": [
        "易用", "上手", "简单", "复杂", "操作", "流程", "直观", "友好",
        "easy", "simple", "intuitive", "user-friendly", "straightforward",
        "difficult", "hard", "complicated", "steep learning curve",
        "beginner", "新手", "入门", "learning", "tutorial",
    ],
    "speed_responsiveness": [
        "速度", "快", "慢", "等待", "响应", "耗时", "加载",
        "speed", "fast", "slow", "quick", "latency", "waiting",
        "processing", "instant", "real-time", "delay", "response time",
        "延时", "响应慢", "加载慢",
    ],
    "accuracy_precision": [
        "准确", "精准", "匹配", "理解", "识别", "误判", "偏差",
        "accurate", "accuracy", "precise", "precision", "match",
        "relevant", "irrelevant", "understanding", "misread",
        "结果不对", "符合预期", "不符合预期",
    ],
    "comparison_product_competitor": [
        "竞品", "竞争对手", "对比", "比较", "vs", "versus",
        "compared to", "better than", "worse than", "difference between",
        "competitor", "competing product",
    ],
    "comparison_product_alternative": [
        "替代", "替代品", "类似产品", "其他工具", "对比", "比较", "vs", "versus",
        "compared to", "better than", "worse than", "difference between",
        "alternative", "substitute", "another tool",
    ],
    "pricing_value": [
        "价格", "贵", "便宜", "性价比", "付费", "免费", "订阅", "费用",
        "price", "cost", "expensive", "cheap", "affordable", "value",
        "subscription", "plan", "pricing", "worth", "money",
        "trial", "credit", "token",
    ],
    "feature_richness": [
        "功能", "丰富", "缺少", "支持", "不支持", "特性", "能力",
        "feature", "functionality", "capability", "support", "lack",
        "missing", "limited", "comprehensive", "rich", "versatile",
        "模板", "风格", "camera control", "motion brush", "lip sync",
    ],
    "ui_ux_design": [
        "界面", "设计", "布局", "美观", "交互", "体验", "ui", "ux",
        "interface", "design", "layout", "visual", "appearance",
        "theme", "dark mode", "responsive", "navigation", "workflow",
    ],
    "overall_satisfaction": [
        "总体", "整体", "综合评价", "推荐", "满意度", "评分", "打分",
        "overall", "general", "recommend", "rating", "score", "stars",
        "overall satisfaction", "would recommend", " thumbs up",
    ],
    "use_case_specific": [
        "场景", "应用", "用途", "案例", "实际", "项目", "创作",
        "use case", "scenario", "application", "project", "creative",
        "marketing", "social media", "education", "entertainment",
        "广告", "运营", "销售", "客服", "教育",
    ],
    "technical_issue": [
        "bug", "故障", "错误", "崩溃", "问题", "异常", "报错",
        "technical", "issue", "bug", "crash", "error", "glitch",
        "problem", "trouble", "fail", "broken", "not working",
        "timeout", "connection", "server", "api error",
    ],
    "customer_support": [
        "客服", "售后", "支持", "工单", "回复", "服务", "帮助中心",
        "customer support", "support", "help center", "ticket",
        "service", "after-sales", "response", "contact support",
    ],
}

# 内容质量最低阈值
MIN_CONTENT_LENGTH: int = 20

# 重复检测相似度阈值
DUPLICATE_SIMILARITY_THRESHOLD: float = 0.80

# 支持的语种
SUPPORTED_LANGUAGES: set[str] = {"zh", "en"}


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def generate_sample_id(index: int, prefix: str = "S") -> str:
    """生成统一格式的样本ID。

    Args:
        index: 样本序号，从1开始。
        prefix: ID前缀，默认为 "S"。

    Returns:
        格式化后的样本ID，如 "S001"。
    """
    return f"{prefix}{index:03d}"


def now_utc_iso() -> str:
    """返回当前UTC时间的ISO 8601格式字符串。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def detect_language(text: str) -> str:
    """基于简单启发式规则检测文本语言。

    检测逻辑：
    - 若文本中包含中文字符（CJK Unified Ideographs），返回 "zh"
    - 否则返回 "en"

    Args:
        text: 待检测的文本内容。

    Returns:
        语言代码 "zh" 或 "en"。
    """
    if not text:
        return "en"
    # 匹配CJK统一表意文字范围
    cjk_pattern = re.compile(r"[\u4e00-\u9fff]")
    return "zh" if cjk_pattern.search(text) else "en"


def compute_text_similarity(text1: str, text2: str) -> float:
    """计算两段文本的相似度（基于字符级n-gram重叠）。

    使用2-gram字符级重叠度作为相似度度量。

    Args:
        text1: 第一段文本。
        text2: 第二段文本。

    Returns:
        0.0 ~ 1.0 之间的相似度分数。
    """
    if not text1 or not text2:
        return 0.0

    def _get_ngrams(text: str, n: int = 2) -> set[str]:
        text = text.lower().strip()
        return {text[i : i + n] for i in range(len(text) - n + 1)} if len(text) >= n else {text}

    grams1 = _get_ngrams(text1)
    grams2 = _get_ngrams(text2)

    if not grams1 or not grams2:
        return 0.0

    intersection = grams1 & grams2
    union = grams1 | grams2
    return len(intersection) / len(union) if union else 0.0


def flatten_dict(
    d: dict[str, Any],
    parent_key: str = "",
    sep: str = "_",
) -> dict[str, Any]:
    """将嵌套字典扁平化。

    例如: {"engagement": {"likes": 10}} -> {"engagement_likes": 10}

    Args:
        d: 待扁平化的字典。
        parent_key: 父键前缀（递归使用）。
        sep: 键名分隔符。

    Returns:
        扁平化后的字典。
    """
    items: list[tuple[str, Any]] = []
    for k, v in d.items():
        new_key = f"{parent_key}{sep}{k}" if parent_key else k
        if isinstance(v, dict):
            items.extend(flatten_dict(v, new_key, sep).items())
        else:
            items.append((new_key, v))
    return dict(items)


def truncate_text(text: str, max_length: int = 100, suffix: str = "...") -> str:
    """截断文本至指定长度。

    Args:
        text: 原始文本。
        max_length: 最大长度。
        suffix: 截断后缀。

    Returns:
        截断后的文本。
    """
    if len(text) <= max_length:
        return text
    return text[: max_length - len(suffix)] + suffix


__all__ = [
    # 异常
    "ValidationError",
    "NormalizationError",
    "UXCodingError",
    # 枚举
    "Sentiment",
    "ContentType",
    "ExclusionReason",
    "SampleTier",
    # 常量
    "UX_THEMES",
    "SENTIMENT_KEYWORDS",
    "THEME_KEYWORDS",
    "MIN_CONTENT_LENGTH",
    "DUPLICATE_SIMILARITY_THRESHOLD",
    "SUPPORTED_LANGUAGES",
    # 工具函数
    "generate_sample_id",
    "now_utc_iso",
    "detect_language",
    "compute_text_similarity",
    "flatten_dict",
    "truncate_text",
]
