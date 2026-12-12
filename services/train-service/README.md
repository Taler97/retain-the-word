# train-service

FSRS-6 计算与个性化参数。**全系统只有这里实现 FSRS 公式**，其他服务只调用不重算。

## 职责
- `POST /train/fsrs/compute`：给定当前 `(S, D)`、距上次复习天数、评分（again/hard/good/easy），返回 `(S', D', 下次间隔)`
- `POST /train/fsrs/curve`：一次返回四档评分各自的去向后（前端预演）
- `GET /train/fsrs/params`：当前通用冷参数（21 个权重）
- `PUT/DELETE /train/params/{user_id}`：个性化参数覆盖（P2 由 model/switch 触发）
- `POST /train/internal/models/import`：离线 trainer 导入候选模型（**只入库不启用**）

## 不做
- 不直接读写 `learning_states` / `review_records`（唯一写者是 srs-service）
- 不做 HTTP 之外的调度、不扫队列
- 不决定"哪些用户该训练"（那是 model-service P2 的事）

## 接口
以 [docs/02-api-contract.md](../../docs/02-api-contract.md) §5 为准：

```jsonc
// POST /train/fsrs/compute
{ "user_id": "u_000007", "word_id": "w_00000042", "rating": "good",
  "hint_level": "none", "stability": 5.0, "difficulty": 5.0, "elapsed_days": 5 }
// →
{ "code": 0, "data": { "next_interval_days": 17, "new_stability": 17.3615,
  "new_difficulty": 4.9902, "retrievability": 0.9,
  "model_kind": "universal", "params_version": "v1" } }
```

- `stability == null` → 新词首评，走 `S0 = w[rating-1]`，`retrievability` 返回 `null`
- 给了 `stability` 却漏 `elapsed_days` → 400（防止静默按 0 天算出偏大的 S'）

## 算法要点（细节见 docs/06）
- `R(t,S) = (1 + FACTOR·t/S)^DECAY`，`DECAY = -0.1542`，`FACTOR = 0.9^(1/DECAY) - 1 = 0.9803464944`
- `D0(G) = w4 - e^(w5·(G-1)) + 1`，夹在 `[1, 10]`；**但在"遗忘后的 D' 回拉"这一步用的是未夹取的 D0(4) = -4.7723**（不等 `w4+1 = 5.1618`），这是最容易抄错的一处
- 间隔：`I = round(S')`，clamp 到 `[1, 36500]`；`next_review = today_local + I`（由 srs-service 算）

## 参数存储（两种实现，按 `TRAIN_DATABASE_URL` 切换）

| 模式 | 触发条件 | 行为 |
|---|---|---|
| 进程内 | 未设 `TRAIN_DATABASE_URL`（默认） | 权重在内存，重启回默认；测试与本地调试够用 |
| PostgreSQL | 设了 `TRAIN_DATABASE_URL` | 读 `fsrs_params_universal`（取 `enabled_at DESC` 最新版），个性化读写 `user_fsrs_models`，`is_active=false` 即停用 |

- 接口不变：`GET /train/fsrs/params`、`GET/PUT/DELETE /train/params/{user_id}`、`POST /train/fsrs/compute`。
- `compute` 仍是纯函数：参数由 store 取好再传进去（docs/07 §1），同输入必同输出。
- 版本号：通用参数为 `v<version>`；个性化用户为 `u<user_id>`（写库后 `params_version` 会变，srs 侧可直接展示）。
- 连不上库不阻断启动：`compute` 回退默认权重，日志报错。

```bash
# 有库时
TRAIN_DATABASE_URL=postgresql://svc_train:<pwd>@127.0.0.1:5432/svc_train uvicorn app.main:app --port 8005
# 真库测试（需先执行 db/baseline/04-svc_train.sql + seeds/01_fsrs_params_universal.sql）
TRAIN_TEST_DATABASE_URL=... pytest -q
```

## 跑起来

```bash
cd services/train-service
pip install -e ".[dev]"
pytest -q
uvicorn app.main:app --port 8005
```

依赖：`fastapi`、`uvicorn`、`pydantic`。无数据库、无外部调用，是最容易先跑通的一环。

## 测试现状
- `tests/test_fsrs_golden.py`：25 例，逐条对 docs/06 §12 的黄金数值（S0/D0/R/成功/遗忘/夹取/护栏）
- `tests/test_api.py`：13 例，接口契约与个性化参数生命周期
- `tests/test_store_db.py`：3 例真实 svc_train（读通用参数 / 写读停用个性化 / 非法权重拒绝），无 `TRAIN_TEST_DATABASE_URL` 则 skip
- 合计 **41 passed**（有库 41；无库 38 passed / 3 skipped）