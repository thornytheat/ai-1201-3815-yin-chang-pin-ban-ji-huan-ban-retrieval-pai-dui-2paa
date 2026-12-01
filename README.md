> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 印厂拼版机换版检索与排队

印厂夜班拼版调度员在系统中处理含开本名和版房队列信号的临时换版单。用纸幅老字号召回版台，再按当前队列版本折算换版等待。缺队列只回稳定窗口。系统给出标明纸幅适配和预计等机来源的先发拼版队列。

## 启动

```sh
docker compose up -d --build
docker compose exec -T app pressforme status
docker compose exec -T app pressforme demo
docker compose exec -T app pytest -q
```

本机接口 [API 文档](http://localhost:18214/docs)。服务使用一个本地 SQLite 数据库，Docker 卷 `desk-state` 保存发布和业务回执。`demo` 使用临时库执行开库、提交、变更、复查和切换五步，打印 JSON。演示数据的业务时钟为 2030 年 6 月 5 日。

## 操作

```sh
docker compose exec -T app pressforme queue-forme --from sample_data/first-press-request.json --groups press-desk
docker compose exec -T app pressforme history
docker compose exec -T app pressforme publish --from sample_data/press-change-notice.json
docker compose exec -T app pressforme switch --generation 1 --cursor 2
```

联排两张换版单（一张急单）并整批签收：

```sh
docker compose exec -T app pressforme lineup-forme --from sample_data/press-lineup-request.json --groups press-desk
docker compose exec -T app pressforme lineup-plate --ticket <回执号> --scope north-plate-room --subject preview-operator --groups press-desk
docker compose exec -T app pressforme lineup-status --ticket <回执号> --scope north-plate-room --subject preview-operator --groups press-desk
```

急单先占等待最短的机台；开机时段重叠的单不会同机，赶不上单上最晚开机时间的机台不进该单候选；越过交班时点的单在回执里标记 `past_handover`。整批签收原子生效：中断恢复后两张单要么都已签收、要么都还待排；与其它回执撞机台时段的签收返回冲突。

`publish` 接受 `--from -` 读取标准输入。退出码 2 表示业务字段无法验证，3 表示游标或幂等标记冲突，4 表示输入文件或状态库不可用。JSON 回执的主列表为 `forme_dispatch_queue`。在已有数据的库中发布时，应先读取 `status` 并更新变更单里的 `expected_cursor`。

本地 Python 3.12 也可直接运行 `pip install -r requirements.txt`、`pip install --no-deps -e .`、`pressforme seed` 和 `pressforme demo`。默认数据库路径 `state/pressforme.sqlite`，可用环境变量 `APP_DB` 或 CLI `--db` 指定。

## HTTP 入口

`POST /press/queue-forme` 接收查询。读取当期回执用 `GET /press/receipts/{identity}?scope=north-plate-room`。写操作 `POST /press/publications` 和 `POST /press/edition-switch` 需要值班凭据。设置 `.env` 的 `APP_OPERATOR_TOKEN` 及授权组 `APP_OPERATOR_GROUPS` 后重建服务，传 `Authorization: Bearer <值班凭据>`。预览样例所需业务授权组为 `press-desk`。

匿名查询使用 `public` 主体，只读取公开资料。`APP_READERS_JSON` 可配置令牌到 `subject` 和 `groups` 的映射。权限由服务端映射解析。值班端可固定 `at` 回放业务，普通查询由服务端取当前时间。本地 CLI 由持有数据库文件权限的操作者使用。
