# 各平台详细采集策略

## 策略分级标准

每次冒烟测试后，根据以下指标判定平台 readiness：

```
readiness = ready | manual_assist | metadata_only | blocked

评估维度：
- search_works: 搜索是否能返回结果
- detail_page_works: 详情页是否能正常打开
- comments_or_transcript_works: 评论/正文是否能提取
- login_required: 是否需要登录
- anti_bot_detected: 是否触发反爬
```

---

## 普通平台（搜索页到详情页）

适用：YouTube、Reddit、B站、知乎、X/Twitter、微信公众号

### 标准流程

1. 打开平台搜索页，输入研究关键词
2. 读取搜索结果列表
3. 逐个进入详情页（视频页、帖子页、回答页）
4. 提取标题、正文、评论
5. 保留 URL 和短证据片段
6. 标准化后保存

### 浏览器执行后端选择

默认使用现有本地浏览器/WebBridge 路径。仅在配置显式允许时，平台模块才可以选择 BrowserAct 作为执行后端。

选择规则：

- 普通 JS 渲染页面：先用 `webbridge`。
- 需要编号元素交互、复杂点击、session 隔离或人工接管：可选 `browser_act`。
- 需要登录、验证码、2FA、付费墙或账号状态变更：记录 blocker 或进入 `manual_assist`，不要自动绕过。

使用 BrowserAct 时，遵循 `references/browser_execution_backends.md`：

- 先读取 `browser-act get-skills core --skill-version <configured_version>`。
- 执行 `Open -> State -> Interact -> State -> Close`。
- 每次页面变化后重新读取 state，旧 index 不复用。
- 将 `collection_backend`、`browser_session_id`、`challenge_status` 和 `backend_blocker` 写入 metadata。

### 各平台注意事项

#### YouTube
- 优先提取评论区，视频简介作为补充
- 评论有嵌套回复结构，保留 thread 关系
- 注意评论区可能默认折叠，需要展开

#### Reddit
- 帖子标题 + 自描述 + 评论区
- 子版块（subreddit）信息保留
- Upvote/downvote 数作为权重参考

#### B站
- **重点清洗**：推荐区（右侧/底部推荐视频）的标题和简介容易混入样本
- 只保留当前视频的标题、简介、评论区
- 评论区有分页，注意楼中楼结构

#### 知乎
- 回答内容为主，问题标题作为上下文
- 回答可能有折叠，注意"显示全部"
- 评论区的评论质量一般较低，选择性保留

#### X/Twitter
- **不适合站内自动搜索采集**
- 最佳方式：通过外部链接池（如搜索结果、分享链接）进入单条推文详情
- 推文 + 回复线程（reply thread）
- 注意推文可能受限（protected tweet）

#### 微信公众号
- 通过搜狗微信搜索进入
- 文章正文为主，底部评论选择性保留
- 部分文章可能需要关注公众号才能阅读

---

## 小红书（专用点击策略）

这是唯一不能直接使用标准流程的平台，需要特殊的浏览器交互策略。

### 为什么需要特殊策略

- 小红书笔记 URL (`/explore/<note_id>`) 直接打开常返回 404 或"当前笔记暂时无法浏览"
- 必须携带有效的 `xsec_token` 和 `xsec_source=pc_search` 参数
- 这些参数只有通过搜索页内部点击才能获得

### 完整流程

1. **打开搜索页**
   ```
   https://www.xiaohongshu.com/search_result?keyword=<关键词>
   ```

2. **读取可见卡片**
   - 等待首屏加载完成
   - 读取可见笔记卡片的坐标和标题
   - 记录每个卡片的位置 (x, y)

3. **CDP 点击卡片**
   - 使用浏览器自动化或 CDP 的点击功能
   - 模拟真实用户点击行为
   - 等待页面跳转
   - 如配置允许 BrowserAct，可用 `state` 的卡片索引替代坐标点击

4. **验证详情页 URL**
   - 确认 URL 包含 `xsec_token=...` 和 `xsec_source=pc_search`
   - 例如：
   ```
   https://www.xiaohongshu.com/explore/698d4d29000000000a030d89?xsec_token=...&xsec_source=pc_search
   ```

5. **提取内容**
   - `.note-content` 或 `.note-text`：笔记正文
   - 评论区：可见评论块
   - 作者信息、点赞数、收藏数

6. **返回搜索页**
   - 浏览器后退到搜索页
   - 准备点击下一张卡片

### 内容抽取规则

- **只抽取详情页内容**，避免搜索页预览文本污染
- 笔记正文保留完整
- 评论只保留可见部分（不展开所有评论）
- 图片 alt 文字如有描述性内容可保留

### 失败处理

| 失败场景 | 处理方式 |
|----------|----------|
| 点击后 404 | 记录 blocker，尝试下一张卡片 |
| "当前笔记暂时无法浏览" | 同上，这是常见情况 |
| 页面加载超时 | 记录 blocker，30秒后重试一次 |
| 首屏无可见卡片 | 滚动一次后重试，仍无则跳过 |
| xsec_token 缺失 | 记录为异常，不入主样本 |

---

## 已关闭/已剔除平台

### 微博
- 默认关闭状态
- 等待登录态和搜索稳定性改善后启用
- 当前 blocker：登录态容易失效，搜索接口变化频繁

### Medium
- 已正式剔除
- 原因：内容质量不稳定，采集成功率低

### Substack / Product Hunt / Hacker News
- 暂不进入采集计划
- 如需启用，先跑冒烟测试评估 readiness
