# 浏览器执行后端设计

## 目标

为社交媒体采集增加可插拔浏览器执行层，使平台采集器可以按任务风险和页面复杂度选择不同后端，而不是把 WebBridge、CDP、BrowserAct 或人工辅助逻辑硬编码进每个平台。

核心原则：

- 后端负责“打开页面、读取状态、点击、输入、提取渲染内容”。
- 平台模块负责“平台策略、样本字段、清洗边界、blocker 记录”。
- 后续 normalize 和 UX coding 不依赖具体浏览器后端。

## 后端分层

| Backend | 用途 | 默认状态 | 适合场景 |
|---------|------|----------|----------|
| `webbridge` | 现有本地浏览器/CDP 操作 | 默认 | 已登录浏览器、普通动态页面、小样本采集 |
| `browser_act` | 可选 BrowserAct CLI 执行层 | 显式开启 | JS 渲染复杂、需要 indexed state、需要 session 隔离或人工接管 |
| `manual_assist` | 人工辅助采集 | 显式记录 | 2FA、登录墙、验证码、平台限制、人工判断必需 |

`auto` 只允许在安全边界内选择已启用的后端。未显式开启 BrowserAct 时，不要调用 `browser-act`。

## BrowserAct 可参考能力

仅将 BrowserAct 作为外部可选执行后端，不复制或内置其反检测、代理、验证码能力。

可参考能力：

1. `Open -> State -> Interact -> State -> Close` 的操作循环。
2. `state` 返回带编号的交互元素，然后用 `click <index>`、`input <index>` 操作。
3. session 命名和隔离，避免多平台/多任务互相污染登录态和 cookies。
4. `stealth-extract <url>` 作为可选的渲染内容提取路径。
5. 遇到验证、登录、2FA 或不确定操作时，转入人工接管或记录 blocker。
6. 运行前读取动态指令：`browser-act get-skills core --skill-version <version>`。

禁止吸收的能力：

- 不要承诺自动绕过 Cloudflare、验证码、登录墙或付费墙。
- 不要默认调用代理池、住宅 IP、指纹伪装或自动验证码求解。
- 不要把 BrowserAct CLI 或第三方服务代码 vendored 到本仓库。
- 不要把用户 cookies、登录态、验证码图片、页面正文上传到未确认的外部服务。

## 配置约定

全局配置：

```json
{
  "browser_backend": {
    "provider": "auto",
    "allow_browser_act": false,
    "require_user_confirmation": true,
    "browser_act_skill_version": "2.0.2",
    "session_prefix": "social-research",
    "close_sessions_after_run": true,
    "fallback_order": ["webbridge", "manual_assist"]
  }
}
```

平台覆盖：

```json
{
  "platforms": {
    "xiaohongshu": {
      "browser_backend": "browser_act",
      "requires_indexed_state": true,
      "manual_takeover_on_challenge": true
    }
  }
}
```

解释：

- `provider`: `auto | webbridge | browser_act | manual_assist`。
- `allow_browser_act`: 必须为 `true` 才能调用 BrowserAct。
- `require_user_confirmation`: 创建浏览器、登录、提交表单、上传文件、代理切换、验证码处理等敏感动作必须确认。
- `session_prefix`: 用于生成稳定 session 名，例如 `social-research-xiaohongshu-001`。
- `fallback_order`: 后端失败后的安全回退顺序。

## 后端抽象建议

后续代码 PR 可新增：

```text
scripts/browser_backends/
├── __init__.py
├── base.py
└── browser_act.py
```

建议接口：

```python
class BrowserBackend:
    def status(self) -> dict: ...
    def open(self, url: str, session_id: str) -> dict: ...
    def state(self, session_id: str) -> dict: ...
    def click(self, session_id: str, index: int) -> dict: ...
    def input(self, session_id: str, index: int, text: str) -> dict: ...
    def extract(self, url: str, mode: str = "rendered") -> dict: ...
    def close(self, session_id: str) -> dict: ...
```

平台模块只接收抽象结果：

```python
{
  "status": "ok | blocked | manual_assist | error",
  "url": "...",
  "title": "...",
  "content": "...",
  "indexed_state": "...",
  "blocker": null,
  "backend": "browser_act"
}
```

## BrowserAct 调用流程

当且仅当配置允许 BrowserAct 时：

1. 运行 `browser-act get-skills core --skill-version <configured_version>`。
2. 读取环境状态、可用 browser id、session 指令和安全指令。
3. 根据平台和任务生成 session id。
4. 对交互任务执行：
   ```bash
   browser-act --session <session_id> browser open <browser_id> <url>
   browser-act --session <session_id> state
   browser-act --session <session_id> click <index>
   browser-act --session <session_id> input <index> "<text>"
   browser-act session close <session_id>
   ```
5. 对单页提取任务可使用：
   ```bash
   browser-act stealth-extract <url>
   ```
6. 每次页面变化后重新读取 `state`。旧 index 视为失效。

## blocker 记录

后端失败不能静默吞掉，必须写入样本或诊断：

```json
{
  "collection_backend": "browser_act",
  "browser_session_id": "social-research-xiaohongshu-001",
  "challenge_status": "none | solved_by_user | blocked | skipped",
  "manual_assist_required": false,
  "backend_blocker": null,
  "backend_notes": null
}
```

遇到以下情况必须记录 blocker 并停止自动化：

- 需要登录、2FA、验证码或人机验证。
- 页面要求上传文件、提交表单或改变账户状态。
- BrowserAct 未安装、未认证或版本不兼容。
- 用户未授权使用 BrowserAct、代理、验证码处理或远程接管。

## 平台接入优先级

1. 小红书：需要搜索页点击、indexed state 和详情页 URL 校验。
2. 微信公众号/Sogou 微信：适合登录态复用和人工接管。
3. X/Twitter：只用于链接池进入单条内容，不做大规模站内搜索。
4. supplemental scrapers：Google Search、Tech Media、Product Hunt 可优先尝试渲染提取。
5. YouTube、Reddit、B站、知乎：保持现有路径，只有动态渲染或验证失败时 fallback。

## 合规边界

Browser backend 只能提高页面执行可靠性，不能改变采集边界：

- 继续保持小样本研究定位。
- 继续保留短摘录和原始 URL。
- 继续尊重平台 ToS、robots、登录要求、版权和隐私规则。
- 继续把验证码、登录失效、付费墙和反爬检测作为 blocker 或人工接管点。
