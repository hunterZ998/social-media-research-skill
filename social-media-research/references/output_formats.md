# 输出文件格式与样本 Schema

## 运行输出目录结构

每次运行生成独立目录：

```
runs/
└── <YYYYMMDD_HHMMSS>_<label>/
    ├── raw_samples.json              # 原始样本（全量）
    ├── raw_samples.csv
    ├── raw_samples.md
    ├── normalized_primary_samples.json   # 主分析样本
    ├── normalized_primary_samples.csv
    ├── normalized_primary_samples.md
    ├── supplementary_samples.json    # 辅助线索
    ├── excluded_samples.json         # 剔除样本
    ├── diagnostics.json              # 平台诊断
    ├── run_summary.md                # 运行总结
    └── smoke_results.csv             # 冒烟结果（smoke/all 命令）
```

---

## 主样本 Schema (normalized_primary_samples)

```json
{
  "sample_id": "S001",
  "platform": "youtube",
  "source_url": "https://www.youtube.com/watch?v=xxxxx",
  "title": "视频标题/帖子标题/问题标题",
  "content": "正文或评论内容（短摘录）",
  "author": "用户名",
  "published_at": "2024-01-15T08:30:00Z",
  "collected_at": "2026-06-28T13:36:18Z",
  "engagement": {
    "likes": 120,
    "replies": 15,
    "shares": 8
  },
  "content_type": "comment | post | reply | article",
  "language": "zh | en | ja | ...",
  "ux_coding": {
    "primary_theme": "主题标签",
    "sentiment": "positive | negative | neutral | mixed",
    "confidence": 0.85,
    "evidence_quote": "支持编码的直接引用（不超过100字）"
  },
  "metadata": {
    "search_query": "匹配的关键词",
    "collection_batch": "A | B | C",
    "collection_backend": "webbridge | browser_act | manual_assist | unknown",
    "browser_session_id": "social-research-youtube-001",
    "challenge_status": "none | solved_by_user | blocked | skipped",
    "manual_assist_required": false,
    "backend_blocker": null,
    "backend_notes": null,
    "needs_manual_review": false,
    "review_reason": null,
    "blocker": null
  }
}
```

---

## 冒烟结果 CSV (smoke_results.csv)

```csv
platform,readiness,search_works,detail_page_works,comments_or_transcript_works,login_required,anti_bot_detected,notes
youtube,ready,true,true,true,false,false,
reddit,ready,true,true,true,false,false,
bilibili,ready,true,true,true,false,false,推荐区需严格清洗
zhihu,ready,true,true,true,false,false,
twitter,manual_assist,true,true,true,true,false,适合链接池采集
wechat,manual_assist,true,true,false,true,false,需搜狗微信
xiaohongshu,manual_assist,true,true,true,true,false,需搜索页点击策略
weibo,blocked,false,false,false,true,true,登录态不稳定
```

---

## 运行总结 (run_summary.md) 模板

```markdown
# Run Summary

- **Run ID**: <timestamp>_<label>
- **Config**: <config_file>
- **Platforms**: [list]
- **Max Samples**: <n>

## Results

| Platform | Primary | Supplementary | Excluded | Status |
|----------|---------|---------------|----------|--------|
| youtube | 7 | 1 | 2 | completed |
| ...

## Total Primary Samples: <n>

## Blockers

- [platform]: [blocker description]

## Manual Review Queue

- [sample_id]: [reason]

## Notes

[any additional observations]
```

---

## 数据分级规则

### 进入主样本 (normalized_primary)

必须同时满足：
1. 内容来自详情页（非搜索页预览）
2. 有明确的 URL 可追溯
3. 内容与研究主题相关
4. 不是纯广告/推广内容
5. 语言可识别

### 降为辅助线索 (supplementary)

- 搜索页摘要（metadata_only 平台）
- 内容相关性存疑
- URL 无法直接访问

### 剔除 (excluded)

记录剔除原因：
- `irrelevant`: 与研究主题无关
- `promotional`: 纯广告/推广
- `blocked_content`: 内容被平台屏蔽
- `unreachable`: URL 无法访问
- `duplicate`: 与已有样本重复
- `quality_too_low`: 内容质量过低（无实质信息）

---

## 浏览器执行后端审计字段

当采集器使用浏览器自动化或人工接管时，在 `metadata` 中记录执行层信息：

| Field | Values | Description |
|-------|--------|-------------|
| `collection_backend` | `webbridge`, `browser_act`, `manual_assist`, `unknown` | 实际执行页面操作的后端 |
| `browser_session_id` | string/null | 后端 session 名称，便于复查日志 |
| `challenge_status` | `none`, `solved_by_user`, `blocked`, `skipped` | 验证/登录/人机挑战状态 |
| `manual_assist_required` | boolean | 是否需要人工接管或人工复核 |
| `backend_blocker` | string/null | 浏览器后端层面的失败原因 |
| `backend_notes` | string/null | 后端观察到的可复核说明 |

示例：

```json
{
  "metadata": {
    "collection_backend": "browser_act",
    "browser_session_id": "social-research-xiaohongshu-001",
    "challenge_status": "blocked",
    "manual_assist_required": true,
    "backend_blocker": "captcha_required",
    "backend_notes": "Search page loaded, detail card required manual verification before extraction"
  }
}
```
