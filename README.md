# MultiRatingsRecommend（MoviePilot 插件）

`MultiRatingsRecommend` 用来统一 MoviePilot 的评分显示和工作流过滤，核心目标是：

- 推荐/搜索/详情/工作流使用同一套评分逻辑
- 订阅前先做关键词拦截 + 评分稳定性拦截
- 减少豆瓣风控风险（缓存优先、网页兜底可控）

> V2 版本：`v0.6.25`；V3 版本：`v3.3.0`（最低要求 MoviePilot `>=3.0.0`）

## MoviePilot V3

V3 使用独立的 `plugins.v3/` 和 `package.v3.json` 实现（当前 `v3.3.0`）：

- 适配 V3 的 `media_source/media_id` 统一主身份（含识别兜底、`async_recognize_media` 回查与 AniList/IMDb 来源支持）
- 通过 `MediaChain.async_tmdb_info` 与 `MediaChain.async_convert_media_identity` 调用宿主能力，移除私有 `TmdbApi` 直接依赖
- 新增音乐实体直通保护（`MusicInfo` / `MediaType.MUSIC`）与模块调用参数签名过滤（兼容 `raise_exception` 等扩展参数）
- 同步 `v0.6.25` 性能优化：实例级共享后台 asyncio loop、元组缓存键、`ContextVar` 工作流标记、`deque` 诊断缓冲与动态推荐缓存清理
- 插件 API 显式声明 `auth="apikey"` 与 `Response[Dict[str, Any]]` 三段式包络返回

### MoviePilot V3 增强能力

- **仪表板（`get_dashboard` / `get_dashboard_meta`）**：键名 `overview`，展示 IMDb 索引条数、列表缓存、豆瓣配额/熔断与 OMDb 状态（自动刷新 60s，不含任何密钥）。
- **移动端桌面小组件（`get_widgets` / `get_widget_data`）**：键名 `overview`（`kind: "metrics"`），提供 4 项核心指标与 3 项运行摘要。
- **插件自有数据库（`get_database_models`）**：将豆瓣评分缓存与网页兜底未命中冷却状态迁移至插件隔离数据库表（`douban_rating_cache`、`douban_web_miss_state`），支持 SQLite 与 PostgreSQL，单行增量写入并自动一次性迁移旧版 `save_data()` 数据（事务提交后清理旧键，旧宿主缺少 `get_database()` 时自动回退）；IMDb 百万行数据集继续保留本地 SQLite 文件原子重建。
- **AI Agent 工具（`get_agent_tools`，仅管理员可用）**：
  - `multi_ratings_status`：只读查询运行状态、熔断配额与可选诊断摘要
  - `multi_ratings_rebuild_imdb`：后台重建本地 IMDb `title.ratings` 索引
  - `multi_ratings_unblock_omdb`：手动解除 OMDb 熔断并清空 IMDb 评分内存缓存

V2 用户继续使用 `plugins.v2/`，两代实现互不覆盖。

## 核心规则（先看这个）

- 主评分（`vote_average`）：`豆瓣` 与 `TMDB` 取低分，缺失时依次回退 `IMDb`、`Bangumi`
- 详情页评分串（`tagline`）：固定顺序 `TMDB / 豆瓣 / IMDb / Bangumi`
- 不再向 `overview` 写“当前分/全部评分”提示文案
- 工作流“过滤媒体数据”读取的也是改写后的 `vote_average`
- 稳定性闸门（用于 `filter_medias_keywords`）：
  - 仅当 `vote_count > min_vote_count` 且 `上映天数 > min_days_since_release` 才放行
  - 若上映日期缺失，则自动降级为只判断 `vote_count > min_vote_count`
- 工作流 TG 通知：会追加“媒体过滤结果”名单，直接显示过滤后媒体名称

## 3 分钟上手（推荐给所有用户）

1. 在 MP 安装并启用插件 `MultiRatingsRecommend`
2. 在插件配置页设置工作流默认值：
   - `workflow_auto_exclude`
   - `workflow_auto_min_vote_count`
   - `workflow_auto_min_days_since_release`
3. 工作流使用标准链路：

```text
获取媒体 -> 过滤媒体 -> 调用插件(过滤媒体关键词) -> 添加订阅
```

4. 在 `调用插件` 节点选择：
   - 插件：`全平台低分保护`
   - 动作：`过滤媒体关键词`
   - `action_params` 可留空 `{}`（自动使用插件默认值）

按工作流单独覆盖参数时，`action_params` 可填：

```json
{
  "exclude": "同性|男同|女同|女童|LGBT|LGBTQ|Gay|Lesbian|BL|GL|Queer|耽美|百合|杜比|Dolby|Dolby\\s*Vision|DOVI|DoVi|\\bDV\\b|HDR10\\+",
  "min_vote_count": 100,
  "min_days_since_release": 14
}
```

## 旧版前端兼容（仅兜底）

如果你的 MP 前端版本不显示 `调用插件` 节点，可临时开启：

- `workflow_auto_filter_enable = true`

开启后会在“获取媒体数据”阶段自动应用同样的过滤规则。
前端升级后，建议回到标准链路并关闭该兜底开关。

## 推荐默认值

- `workflow_auto_exclude`：
  `同性|男同|女同|女童|LGBT|LGBTQ|Gay|Lesbian|BL|GL|Queer|耽美|百合|杜比|Dolby|Dolby\s*Vision|DOVI|DoVi|\bDV\b|HDR10\+`
- `workflow_auto_min_vote_count`：`100`
- `workflow_auto_min_days_since_release`：`14`
- `enable_douban_web_fallback`：建议默认关闭；只在确有需要时开启

## 常用配置项

- 基础开关：`enable`、`enable_douban`、`enable_imdb`
- IMDb：`imdb_source`、`imdb_ratings_path`、`omdb_api_key`
- 豆瓣兜底：`enable_external_douban`、`external_douban_url_template`
- 工作流默认值：
  - `workflow_auto_exclude`
  - `workflow_auto_min_vote_count`
  - `workflow_auto_min_days_since_release`
- 旧版前端兜底：`workflow_auto_filter_enable`

## 插件 API

- `GET /api/v1/plugin/MultiRatingsRecommend/imdb/status`
- `POST /api/v1/plugin/MultiRatingsRecommend/imdb/rebuild`
- `POST /api/v1/plugin/MultiRatingsRecommend/imdb/unblock`

V3 API 统一返回 `{ "success": bool, "message": str, "data": ... }` 三段式包络，支持 `X-API-KEY` 请求头或 `apikey` 查询参数鉴权。

## 文档索引

- 工作流模组快速配置：`docs/WORKFLOW_MODULE_QUICKSTART.md`
- 评分链路排障与字段逻辑：`docs/RATING_LOGIC_MAP.md`
