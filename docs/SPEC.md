# 老厂房摄制许可会话问答接口与数据契约

摄制条款版本 → 会话上下文 → 当前按人授权和旧版失效 → 新版原文引用。同一查询固定读一个 SQLite 版本。配置表不变时，发布复用之前的模块版本；倒排只复制原有效切片并替换受影响的键。

## 业务请求

- `POST /api/ask-permit` 接受 `query`、`scope`、`limit`、`facts` 及可选 `thread`。`query` 最长 480 个字符，结果量上限 20。样本业务字段为 `location_id`, `shoot_context`, `permit_at`, `min_area_capacity`, `max_lot_distance`, `min_escort_count`。
- `POST /api/releases` 接受 `command`、`expected`、`reason`、按模块传递的 `operations`、`withdrawals` 或独立 `restore`。每项变更全量替换同键记录，`{"ref":"物料标识","delete":true}` 删除原记录。相同命令重试返回原回执；以同一标识提交不同内容返回 409。
- `GET /api/status` 返回已提交的版本号、当前模块摘要和最近 15 次发布。每条查询也记录版本、请求者和结果数量。有效期及窗口为 `[starts, ends)`，时间字段按 UTC 秒处理，样本用独立重放时钟。
- 同一 `thread`（且 actor/scope 相同）的续问共享一条时限记忆：上一轮认出的拍摄事项词（词条形式与展开）与别名绑定以结构化线索存入 `lookups.clue`，窗口为 900 秒。指称型续问（`那条呢`、`再说一下`、`这个场地呢`）只继承经过场地/数值过滤的事项词，不整句沿用旧场地名称、场地编码或人数/距离门槛；当前请求自带的 `facts` 永远是本轮数值条件的唯一来源。词典更新删除旧俗称后，窗口内的续问仍可用记住的别名绑定展开；当前发布词典中的同形词条优先于记忆。超出窗口或切换 actor/scope 后不继承。
- 权限在候选进入召回融合之前生效：`permit_entitlement` 为当前 actor 计算允许的 `access_class` 集合，倒排词通道与业务域通道都只在该可见集合内打分和融合；被收回的条款既不进入 `result`/引用，也不计入 `context.recall`。查询只返回可逐字核对的条款引用，不创建审批单或工单（反馈/曝光分配入口保持不支持）。
- 结果信用度与候选筛选属于业务规则。主要文本通道以标题、别名和原文的命中权重结合当前可见集合的逆文档频率打分；另一条按业务字段独立召回。秩融合对每路第 r 位累加 `权重 / (常数 + r)`，同分按记录号。窗口、权限、禁用和版本条件仍能淘汰命中项。

## 发布表字段

| 模块表 | 职责 | 字段 |
|---|---|---|
| `shoot_terms` | 组合词条按业务域和有效期解析，再沿别名展开。 | `form`, `expansions`, `scope`, `priority` |
| `permit_passages` | 维护倒排索引，并把业务域的独立召回与词语召回做秩融合。 | `label`, `group`, `field`, `keywords`, `location_code`, `quality`, `topics`, `access_class`, `clause_family`, `issued_at`, `clause_version`, `area_capacity`, `outlet_distance`, `clause_age`, `lot_distance`, `night_hours`, `operator_refs`, `lighting_noise`, `authorization_days`, `security_escort`, `permit_id_matches`, `lot_boundary_error`, `expired_appendices`, `signed_revisions`, `version_pause`, `liability_windows`, `excerpt_chars`, `venue_mentions`, `context_distance`, `scope_confidence` |
| `location_context` | 用场地工种标签消歧续问中的空间指代 | `tags`, `minimum`, `boost` |
| `permit_entitlement` | 按经办人及允许的场地范围再次核对访问 | `target`, `actors`, `allowed` |
| `revision_embargo` | 有同系新版时旧条款不进入引用 | `field`, `ceiling`, `tenure` |
| `citation_spans` | 从持证版本提取可逐字核对的字符片段 | `sentences`, `minimum`, `limit` |
| `permit_answer` | 按交付门槛生成业务动作，附参考数据和诊断。 | `group_cap`, `min_score` |

## 异常与恢复

单行时间区间倒置、重复业务键、已删除记录重复删或同一作用域内规则重叠时，发布回执登记原因码，保留同批其他有效变更。
通过 `restore` 指向已提交版本，系统提交一个新的发布号。撤回登记及当前的权限或禁用表继续生效，可由发布者单独调整。
查询降级统一由相同业务路径输出。无匹配时 `result` 为空，`context.decision` 返回带 `no_action` 的结论。
