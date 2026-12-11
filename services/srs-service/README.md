# srs-service

词书、分层随机抽词、学习/复习会话、FSRS 调度、生词本。用户每天打开 App 看到的主流程。

## 职责
- 词书管理与切换（同一时间一本当前词书）
- 分层随机抽词（高频 5 / 中频 3 / 低频 2，层内随机、跨天去重、层抽空顺延）
- 新词学习会话 + 自评三档（不认识/模糊/认识 → again/hard/good）
- 复习会话 + 四档评分（忘记/困难/良好/简单），调 train 算下次间隔
- 今日任务编排：昨日未通过 → 今日到期 → 今日新词
- 断点续学
- 生词本（自动收集 + 手动）
- 连续天数、今日结算

## 不做
- **绝对不能**实现 FSRS 公式，必须调 `train-service /train/fsrs/compute`；不可用时**降级**（不推进间隔、次日重试）
- 不存词条正文（调 word-service 取）
- 不做文章相关的事

## 接口
以 [docs/02-api-contract.md](../../docs/02-api-contract.md) §4 为准，前缀 `/srs`：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/srs/books?category=` | 词书列表（含 `learned_count`/`progress`/`joined`/`is_current`/`completed`） |
| GET | `/srs/books/{id}` | 词书详情（进度按"已学词/总词"实时算，98% = 本册完成） |
| POST | `/srs/books/{id}/join` | 选词书（幂等，切当前书不丢进度） |
| GET | `/srs/today` | 今日任务：again / due / new 三段 + 积压告警 |
| POST | `/srs/draw` | 抽词（同日幂等；`reused=true` 表示命中今日抽词） |
| POST | `/srs/skip/{word_id}` | 跳过新词（记 `skipped`，当天不再抽到） |
| GET | `/srs/session/new?session_id=` | 开新词会话 / 断点续学 |
| POST | `/srs/session/new/submit` | `{session_id, word_id, self_eval}` |
| GET | `/srs/session/review?session_id=` | 开复习会话 / 断点续学 |
| POST | `/srs/session/review/submit` | `{session_id, word_id, rating, hint_level}` |
| GET | `/srs/state/{word_id}` | 单词学习状态 |
| GET | `/srs/notebook?source=&page=&page_size=` | 生词本（可按来源筛） |
| POST | `/srs/notebook/add` | 手动加入 |
| DELETE | `/srs/notebook/{word_id}` | 移出（重复移除 → 404/40003） |
| GET | `/srs/streak` | 连续天数 |
| POST | `/srs/internal/states/batch` | 批量查状态（给 read 判生词），>2000 → 10003 |
| GET | `/srs/internal/states/{user_id}` | 全量分页（deprecated，训练走下面这个） |
| GET | `/srs/internal/reviews/export` | 复习记录导出（白名单字段，给 train 训练） |

身份：`X-User-Id`（或 `Authorization: Bearer <JWT>`），时区：`X-User-TZ`（IANA 名，缺省 `SRS_DEFAULT_TZ`）。

## 设计决定（与 docs/02、docs/07 对齐）
- **D-1 ID**：库内主键 bigint，接口直接收发整数字符串（`u_0007` 这类前缀由网关/前端呈现，服务不做装饰）。
- **D-2 时区**：`X-User-TZ` 进 ContextVar（`app/tzctx.py`），"次日 00:00" 一律按用户本地日算，转 UTC 落库。
- **D-3 compute 降级**：超时/5xx/坏 payload 一律 `degraded=true`，不推进 S/D、间隔不变、`next_review_at` 顺延次日，`review_records` 照写（训练数据不断）。
- **D-4 每日抽词幂等**：`daily_draws` 唯一键 `(user_id, draw_date)`，重复调用返回 `reused=true`。
- **D-5 抽词去重**：已学过 ∪ 已跳过 ∪ 今日已抽，全部排除；候选不足时按 5:3:2 的比例缩放而不是硬凑。

## 自有库
`svc_srs`：`books`、`book_words`、`user_books`、`daily_draws`、`daily_draw_words`、`learning_states`、`review_records`、`new_word_records`、`sessions`、`notebook_entries`。详见 [docs/03-db-schema.md](../../docs/03-db-schema.md) 第 3 节。

**核心表**：`learning_states`（每用户每词一行，复习队列扫 `idx_user_next_review`）；`review_records`（训练导出源）。

## 跑起来

```bash
cd services/srs-service
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
uvicorn app.main:app --port 8002
```

**本地联调前先灌一本样例词书**（否则抽词无词可抽）：

```bash
psql "postgresql://svc_srs:<pwd>@<host>:5432/svc_srs" -f ../../seeds/02_srs_dev_book.sql
curl -H "X-User-Id: 7" -X POST localhost:8002/srs/books/1/join
curl -H "X-User-Id: 7" -X POST localhost:8002/srs/draw
```

`/healthz` 只要进程活着就 200（容器探针不会被数据库故障拖进重启循环）；
`/readyz` 在连接池未就绪时返回 503。启动时连不上库默认只告警不退出，
要"连不上就退出"的生产语义，设 `SRS_STRICT_STARTUP=true`。

**没有 train-service 也能跑完整学习流程**：设 `SRS_FAKE_COMPUTE=true`，提交新词/复习时
按固定表返回间隔（again 1 / hard 3 / good 7 / easy 15 天，`degraded=false`、`reason=fake`），
适合前端联调或演示；它不写假稳定性，S/D 原样回传。

## 真库联调（推荐，比 fake 更能抓 SQL 错）

`tests/test_integration_pg.py` 默认 skip，只有给了真库才跑：

```bash
export SRS_TEST_DATABASE_URL="postgresql://svc_srs:<pwd>@127.0.0.1:5432/svc_srs"
pytest -q                 # 含 2 条真库用例：学新词落库 / 到期复习走记录
```

它会用随机 9 位 `user_id` 隔离数据，跑完只删自己的行，不碰种子词库。

**时间列有个关键约定**：库里是 `timestamp without time zone` 存 UTC。
应用的 `now()` 是 naive UTC，而 PG 的 `now()` 按**会话时区**算，
所以连接池必须用启动参数 `server_settings={"timezone": "UTC"}` 钉死（`app/db.py`）。
只在 `init` 钩子里 `SET TIME ZONE` 不够——asyncpg 回池会 `RESET ALL` 抹掉它。
详见 [docs/08](../../docs/08-srs-决策与接口增补.md) D-10。

依赖：`fastapi`、`uvicorn`、`pydantic`、`asyncpg`、`httpx`、`tzdata`。`asyncpg` 缺失时进程仍可启动（仅 `/healthz` 可用），所有取数接口会明确报错，不会静默返回空。

## 测试现状
- `tests/test_fsrs_golden.py`：不测本服务（FSRS 在 train-service）
- `tests/test_api.py`：17 个 HTTP 端到端用例（fake repo/clients），覆盖抽词配额、幂等、次日到期、提示降档、降级不写脏、断点续学、生词本、内部导出
- `tests/test_clients.py`：8 个下游客户端用例（重试、5xx 不重试、坏 payload、设置回落）
- `tests/test_fake_compute.py`：3 例，验证 `SRS_FAKE_COMPUTE` 开关，以及"开关关着时降级老路径不被破坏"
- `tests/test_integration_pg.py`：5 例真实 PG（学新词落库 / 到期复习 / 事务回滚 / 事务提交 / 并发抽词只收敛一批）
- 合计 **185 passed**（含 5 例真库；无库时 180 passed / 5 skipped）

## P0 交付
- [x] 词书管理、分层抽词
- [x] 学习 / 复习会话 + 提交
- [x] 调 train.compute 算间隔（含降级）
- [x] 断点续学、生词本、连续天数
- [x] 内部接口：批量查学习状态、导出复习记录
- [x] 真实 PostgreSQL 集成测试（`tests/test_integration_pg.py`）
- [ ] 与 word-service 联调（词条正文、释义、发音）
- [ ] `draw` 的并发幂等仍靠唯一约束兜底（`ON CONFLICT DO NOTHING`），未压测
- [ ] 复习提交/新词提交已同事务；draw 的并发幂等仍靠唯一约束兜底