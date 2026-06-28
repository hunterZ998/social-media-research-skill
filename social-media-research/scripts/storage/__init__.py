"""
storage 包 - 数据存储和格式化输出模块

提供JSON、CSV、Markdown等多种格式的数据输出功能，
以及运行报告生成工具。
"""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from parsers import flatten_dict, now_utc_iso


__all__ = [
    "flatten_dict",
    "now_utc_iso",
]
