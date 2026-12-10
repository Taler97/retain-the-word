# train-service

FSRS 冷参数管理 + 个性化权重训练。纯计算服务，独立出来是因为训练计算密集、需聚合全量复习记录，与学习主流程解耦。

## 职责
- 维护通用冷参数（P0 硬编码一套）
- `compute`：根据当前稳定度、间隔、评分、提示级别算下次间隔
- 数据准备度计算（复习记录数、覆盖词数、时间跨度、评分多样性）
- 个性化训练（P2）：触发、进度、留出验证、模型切换、定时重训

## 不做
- **绝对不能**写学习记录或复习记录（只读 srs 的数据）
- 不接触词条、不接触文章

## 接口
见 [docs/02-api-contract.md](../../docs/02-api-contract.md) 第 5 节。前缀 `/train`。

## 自有库
`svc_train`：`fsrs_params_universal`（P0）、`training_tasks`（P2）、`user_fsrs_models`（P2）。详见 [docs/03-db-schema.md](../../docs/03-db-schema.md) 第 4 节。

## P0 交付
- 硬编码通用 FSRS 参数
- `fsrs/params` 返回参数集
- `fsrs/compute` 能根据评分返回合理间隔（P0 可用简化逻辑，保证 srs 主流程跑通；P2 上真实模型）
- **兜底**：本服务挂掉时，srs 用默认参数继续调度
