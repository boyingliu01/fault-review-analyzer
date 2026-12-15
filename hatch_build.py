"""hatchling 构建钩子：规范库存在才打进 wheel。

## 为什么需要这个钩子

`[tool.hatch.build.targets.wheel.force-include]` 对**不存在的源直接抛错**
（官方文档："Sources that do not exist will raise an error"）。而本仓有两种形态：

| 形态 | `data/standards/production/` | force-include 结果 |
|---|---|---|
| 内部仓 | 25 个家族齐全 | 正常打包 |
| **公开仓** | 被 `.gitignore` 排除（公司资产） | **构建失败** |

公开仓的 CI 因此红在 `pip install -e ".[dev-slim]"`：

    FileNotFoundError: Forced include not found:
      .../data/standards/production/android_coding_standards.json

## 做法

把 `force-include` 从静态配置移到这个钩子里，**按实际存在的文件生成**：

- 有规范库 → 逐个映射进 `src/data/standards/production/`（与原先行为一致）
- 没有规范库 → 不加任何映射，wheel 照常构建（装完规范匹配为空，但**代码可用**，
  这与 `knowledge/manager.py` 的降级口径一致）

## 为什么不"放个占位文件糊弄过去"

占位 JSON 会让 `_load_category_file` 尝试解析它，错误信息变成"规范文件格式非法"，
而真实原因是"这份资产不在公开面"。空映射让"没有"就是"没有"，与运行时判据同构。
"""

from __future__ import annotations

from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

#: 仓库内规范库相对路径；wheel 内的落点（与 knowledge.manager 的安装态探测一致）。
SOURCE_DIR = "data/standards/production"
TARGET_DIR = "src/data/standards/production"

#: **合成样例库**：公开仓里唯一可用的规范库，必须随包分发——
#: 否则公开仓装出来的 wheel 完全没有规范可比，用户看到的是"规范匹配为空"。
#: 它是我们自己的数据，不受外置影响，所以**无条件映射**（存在即打包）。
EXAMPLE_DIR = "data/standards/example"
EXAMPLE_TARGET = "src/data/standards/example"


class StandardsForceIncludeHook(BuildHookInterface):  # type: ignore[misc]
    """按实际存在的规范库文件生成 force-include 映射。"""

    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict) -> None:  # noqa: ARG002
        """在 wheel 构建前，把存在的规范库文件加进 force-include。

        `version` 参数由 hatchling 传入（"standard"/"editable" 等），本钩子两种模式
        都要生效——`pip install -e` 走的正是 editable 分支，而 CI 红就红在那里。
        """
        force_include: dict[str, str] = build_data.setdefault("force_include", {})
        # 合成样例：无条件（它是公开仓唯一可用的库）
        self._map(force_include, EXAMPLE_DIR, EXAMPLE_TARGET, pattern="*.json")
        # 真实库：存在才映射（公开仓没有）
        self._map(force_include, SOURCE_DIR, TARGET_DIR, pattern="*_standards.json")

    def _map(self, force_include: dict[str, str], rel: str, target: str, *, pattern: str) -> None:
        """把 `rel` 下匹配 pattern 的文件映射到 wheel 内 `target`。目录不存在则跳过。"""
        source = Path(self.root) / rel
        if not source.is_dir():
            return
        for path in sorted(source.glob(pattern)):
            force_include[str(path)] = f"{target}/{path.name}"
