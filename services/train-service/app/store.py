"""参数仓库：默认权重 + 用户个性化权重覆盖。

第一阶段用进程内字典，接口形状保持不变；接 DB 时只替换这一层的实现即可
（表结构见 docs/06 的 user_fsrs_params）。注意：**compute 是纯函数，不读 DB**
——参数由这里取好后传进去，保证同输入必同输出，可回放、可单测。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.fsrs import FSRS6_DEFAULT_WEIGHTS, Params

log = logging.getLogger("train.store")


@dataclass
class UserParam:
    user_id: int
    weights: tuple[float, ...]
    version: str = "v1"
    source: str = "personalized"


class ParamStore:
    def __init__(self) -> None:
        self._by_user: dict[int, UserParam] = {}
        self._candidates: dict[str, dict] = {}
        self._default = Params()

    @property
    def default_params(self) -> Params:
        return self._default

    def get(self, user_id: int) -> Params:
        """没有个性化参数就用默认权重 —— 这是常态，不是错误。"""
        row = self._by_user.get(user_id)
        if row is None:
            return self._default
        try:
            return Params(weights=row.weights)
        except Exception as exc:  # 权重被写坏了，宁可回退也不让用户学不了
            log.error("用户 %s 的权重非法，回退默认：%s", user_id, exc)
            return self._default

    def kind_of(self, user_id: int) -> str:
        return "personalized" if user_id in self._by_user else "universal"

    def put(self, user_id: int, weights: tuple[float, ...], version: str = "v1") -> UserParam:
        params = Params(weights=weights)  # 先用 Params 校验，非法直接抛
        row = UserParam(user_id=user_id, weights=tuple(float(w) for w in params.weights), version=version)
        self._by_user[user_id] = row
        log.info("写入个性化权重 user=%s version=%s", user_id, version)
        return row

    def delete(self, user_id: int) -> bool:
        return self._by_user.pop(user_id, None) is not None

    def count(self) -> int:
        return len(self._by_user)

    def reset(self) -> None:
        self._by_user.clear()
        self._candidates.clear()

    # --- 离线候选模型（P2）：只存不启用，等 model/switch 来启用 ---

    def import_candidate(
        self,
        *,
        model_id: str,
        user_id: int,
        weights: tuple[float, ...],
        holdout_rmse: float,
        baseline_rmse: float,
        algorithm: str = "FSRS-6",
        git_sha: str = "",
    ) -> None:
        self._candidates[model_id] = {
            "model_id": model_id,
            "user_id": user_id,
            "algorithm": algorithm,
            "weights": tuple(weights),
            "holdout_rmse": holdout_rmse,
            "baseline_rmse": baseline_rmse,
            "git_sha": git_sha,
            "is_active": False,
        }
        log.info(
            "候选模型入库 model=%s user=%s (holdout=%.4f baseline=%.4f)",
            model_id, user_id, holdout_rmse, baseline_rmse,
        )

    @property
    def candidates(self) -> dict[str, dict]:
        return dict(self._candidates)


STORE = ParamStore()
DEFAULT_WEIGHTS = tuple(FSRS6_DEFAULT_WEIGHTS)