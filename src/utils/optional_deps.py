"""可选依赖（extra）缺件时的统一提示。

为什么需要它：issue #26 要求"新团队 `pip install` 一次即可跑单故障复盘"，判据是
**装得少**——核心依赖集不能再带上 `sentence-transformers`（传递拖入 torch）、
`hdbscan`、`umap-learn`、`scikit-learn`。它们下沉进 `[clustering]` extra 之后，
只跑批量聚类的人如果忘了装 extra，原来收到的是裸 `ModuleNotFoundError: No module
named 'hdbscan'`——那等于把"该装什么"这道题丢回给用户猜，而且报错点距离真正的
配置动作（选哪个 extra）隔了好几层调用栈。

本模块把这些点换成一句可直接执行的指令。约束：

- **只在既有的懒加载位置使用**。这些包在 `src/` 从不在模块顶层 import（顶层 import
  会让"只跑单故障复盘"的安装也付出 import torch 的冷启动代价），把懒加载改回顶层
  等于把 extra 拆分作废——这条由 `tests/test_dependency_hygiene.py` 锁住。
- 不吞异常：仍然向上抛，只是换成带行动指令的类型。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType


class OptionalDependencyError(ImportError):
    """所需能力属于某个可选 extra，而当前安装没带它。

    继承 `ImportError` 而不是 `Exception`：调用方原本就可能按 `ImportError` 兜底，
    换成一个毫不相关的基类会让既有的降级分支静默失效。
    """

    def __init__(self, module: str, extra: str, *, feature: str = "") -> None:
        self.module = module
        self.extra = extra
        lead = f"{feature}需要 `{module}`" if feature else f"当前安装不含 `{module}`"
        super().__init__(
            f"{lead}——它由可选组 `[{extra}]` 提供。"
            f"需要该能力时执行：pip install 'fault-review-analyzer[{extra}]'"
        )


def import_optional(module: str, *, extra: str = "clustering", feature: str = "") -> ModuleType:
    """导入属于某个可选 extra 的模块，缺件时给出可执行的安装指令。

    Args:
        module: 顶层模块名，如 ``hdbscan``。
        extra: 提供该模块的 optional-dependencies 组名。
        feature: 人类可读的能力名，用于报错首句（如 ``"HDBSCAN 聚类"``）。

    Returns:
        已导入的模块对象。

    Raises:
        OptionalDependencyError: 模块不可导入。
    """
    try:
        return importlib.import_module(module)
    except ImportError as error:
        raise OptionalDependencyError(module, extra, feature=feature) from error
