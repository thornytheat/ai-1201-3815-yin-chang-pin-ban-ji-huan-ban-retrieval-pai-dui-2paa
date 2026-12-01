# 印厂拼版机换版检索与排队的请求和发布契约

## queue-forme 请求字段

| 字段 | 类型 | 样例 |
|---|---|---|
| `pressroom` | 业务范围编码 | `north-plate-room` |
| `subject` | 稳定业务主体编码 | `preview-operator` |
| `text` | 查询原文，最多 1000 字符 | `ＤＥＭＹ` |
| `at` | 含时区偏移的时间，仅值班回放使用 | `2030-06-05T14:00:00Z` |
| `request_id` | 当期幂等键，可选 | `desk-preview` |
| `limit` | 1 到 30 条 | `3` |

`facts` 接受下表字段，数字必须有限，时间统一转为 UTC。`!` 或 `-` 可在单独的检索词前表示排除。普通查询的业务时点由服务器确定。

| 业务字段 | 类型 | 示例 |
|---|---|---|
| `stock_width` | `number` | `460` |
| `grain` | `text` | `"long-grain"` |
| `colors` | `number` | `4` |
| `wait_limit` | `number` | `45` |

## 状态与生效

`publication` 唯一标记一张变更单，`expected_cursor` 是发单时查询到的记录游标。`changes` 包含 `put` 和 `delete` 操作。`press` 是主记录类型，属性明细可查看 `sample_data/press-opening.json`。`alias` 指向主记录，`signal` 保存上游观测，`block` 保存独立运行禁用。一个变更单内同一记录只接受一次。非法普通录入按行隔离，破损停用命令使整张变更单回滚。

发布和代际切换串行提交。`generation` 表示被读到的目录，`cursor` 表示最近成功的目录写操作。切换旧代际时当前停用登记仍然生效。`valid_from` 包含起始时点，`valid_until` 到达即失效。读取方先锁定一个发布视图，再沿检索、资质判断、结果编排及回执写入传递版本。

## 结果

正常动作 `dispatch-print-forme` 会返回 `forme_dispatch_queue` 及入选来源。无法自动裁决时返回 `hold-for-plate-inspection`，`reasons` 按业务拒绝原因汇总。回执绑定主体、即时授权组和发布游标，重试相同幂等键可凭回执复现当期决策。`as_of` 为决策时点，`decision_window` 列明复核截止时点。授权变化、运行禁用生效或回执到期后，重新查询需要使用新的幂等键。

值班签收可调用 `POST /press/receipts/{identity}/queue-plate?scope=north-plate-room`，请求体为 `{"choice":"候选标识"}`。调用者须具备当期回执的主体和授权组。服务保存首次签收时间、回执版本及业务证据。

## 联排回执（整批签收）

`POST /press/lineup-forme`（CLI `lineup-forme`）把多张换版单联排成一份可整批签收的回执。请求字段在 `subject`、`pressroom`、`at`、`request_id` 之外增加：

| 字段 | 类型 | 说明 |
|---|---|---|
| `shift_handover` | 含时区偏移的时间 | 交班时点，必须晚于 `at` |
| `orders` | 2 到 8 张单 | 恰好一张 `urgent: true`，`order_id` 不得重复 |

每张单的 `text`、`facts`、`limit` 与 queue-forme 检索一致，另需 `occupy_minutes`（1–480 占机时长）和 `latest_start`（最晚开机时间）。

排定规则：急单先排，拿等待最短的机台。机台预计开机时点为 `at` 加等机分钟，再避开本批已排时段和其它回执已签收时段；由此仍晚于 `latest_start` 的机台不进该单候选（计入 `rejected.latest_start_missed`）。同一机台上开机时段不得重叠。占机结束越过 `shift_handover` 的单标记 `past_handover`。全部单排定则回执 `action` 为 `dispatch-press-lineup`，否则为 `hold-lineup-for-review` 且不可签收。

`POST /press/receipts/{identity}/lineup-plate?scope=...` 整批签收：单个事务写入全部单的签收行，中断恢复后每张单要么都已签收、要么都还待排；与其它已签收回执开机时段重叠即冲突 `lineup_window_conflict`；重复签收按首次签收时间复现，不产生第二次生效。`GET /press/receipts/{identity}/lineup?scope=...` 恢复查询每张单的签收状态和开机机台。联排回执同样绑定主体、即时授权组和发布游标，`request_id` 幂等。
