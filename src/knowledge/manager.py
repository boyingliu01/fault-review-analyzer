"""规范知识库管理器 - 加载和管理研发规范"""

from __future__ import annotations

import json
import os
import unicodedata
from pathlib import Path

from loguru import logger

from src.core.models import StandardCategory, StandardRule

#: PDF 文本层把汉字写成同形异码位的两个 Unicode 区块（#90 实测：183 条规范里
#: 1314 个字符命中，涉及 217 条）。它们不是"另一个字"，是同一个字的另一种码位。
_RADICAL_RANGES: tuple[tuple[int, int], ...] = ((0x2E80, 0x2EFF), (0x2F00, 0x2FD5))

#: NFKC 能还原之外的兜底：CJK 部首补充区的"简化形"没有规范分解（NFKC 恒等），
#: 只能按字形对照。表内是库内实测出现的全部 10 个；未登记的部首原样保留——
#: 宁可留一处可见噪声，也不猜一个可能错的字。
_SIMPLIFIED_RADICALS: dict[int, str] = {
    0x2EC4: "西",
    0x2EC5: "见",
    0x2EC9: "贝",
    0x2ECB: "车",
    0x2ED3: "长",
    0x2ED4: "门",
    0x2EDA: "页",
    0x2EDB: "风",
    0x2EE2: "马",
    0x2EEC: "齐",
}


def _is_radical(ch: str) -> bool:
    return any(lo <= ord(ch) <= hi for lo, hi in _RADICAL_RANGES)


def _normalized_char(ch: str) -> str:
    if not _is_radical(ch):
        return ch
    mapped = unicodedata.normalize("NFKC", ch)
    if mapped != ch and len(mapped) == 1:
        return mapped
    return _SIMPLIFIED_RADICALS.get(ord(ch), ch)


def normalize_radicals(text: str) -> str:
    """把 Kangxi 部首 / CJK 部首补充区的同形异码位还原为常用汉字（#90）。

    在**装载层**归一而不是改写入库 JSON：库文件保持 PDF 抽取的原貌（出处清单
    `standards_provenance.json` 记录的就是那份字节），而规范匹配、LLM 提示词与
    人读报告看到的都是常用汉字——否则 `常⻅`/`⻓度`/`⻛险` 这类词会同时伤害
    词面通道与精排（#90 的 J000020 说明段即此类残缺）。
    """
    return "".join(_normalized_char(ch) for ch in text)


def _reject_duplicate_ids(incoming: StandardCategory, known: set[str], file_path: Path) -> None:
    """后加载类别里与已加载类别重复的规则 id ⇒ **抛错**，不是告警后静默取舍。

    Delphi 走查 AR-04 指出：原来只打一条 WARNING 就继续，等于"发现了数据冲突
    但照样丢一份"——WARNING 在无人值守的批量装载里等于没有。规则 id 是全局契约
    （`id == code`，见 tests/knowledge/test_standards_data_contract.py），
    两份规范撞 id 就一定有一份的条文会被丢掉，这是**数据完整性错误**，必须让
    装载失败、让测试当场红，而不是留下一份看起来完整的库。

    正常数据下这条永远不会触发（实测全库 0 重复 id）：它的作用是让"以后有人
    引入撞名分册"变成一次可见的失败，而不是又一次静默丢数据。
    """
    clashes = sorted(rule.id for rule in incoming.rules if rule.id in known)
    if not clashes:
        return
    shown = f"{clashes[:10]}{' …' if len(clashes) > 10 else ''}"
    raise ValueError(
        f"规范类别 {incoming.id} 在 {file_path.name} 里与已加载类别有重复规则 id：{shown}。"
        f"规则 id 必须全局唯一（契约 id == code），否则其中一份条文会被丢弃。"
        f"请给不同分册配置不同的 id 前缀。"
    )


class StandardsManager:
    """规范知识库管理器 - 负责加载和管理研发规范"""

    def __init__(self, data_dir: Path | str | None = None) -> None:
        self._data_dir = Path(data_dir) if data_dir else self._get_default_data_dir()
        self._categories: dict[str, StandardCategory] = {}
        self._rules_index: dict[str, StandardRule] = {}
        self._load_all()

    @property
    def data_dir(self) -> Path:
        """实际使用的规范库目录（报错文案要说得出路径）。"""
        return self._data_dir

    @property
    def rule_count(self) -> int:
        """已装载的规则条数；0 表示"没有规范可比"，与"没有违规"是两回事。"""
        return len(self._rules_index)

    def _get_default_data_dir(self) -> Path:
        """规范库目录。

        `STANDARDS_DATA_DIR` 优先——它是显式覆盖的出口（源码检出指向别处、或运维想换库时用）。

        #48 方案 A 之后，规范库**随 wheel 分发**（见 pyproject 的 force-include），因此安装态
        也能拿到非空规范库，不再依赖调用方记得设 `STANDARDS_DATA_DIR`。探测顺序：

        1. 仓库根 `data/standards/production`（源码检出 / editable 安装的真实位置）；
        2. 包内 `src/data/standards/production`（wheel 安装态，由 force-include 打进来）；
        3. 合成样例库 `example/`（**公开仓里唯一可用的库**，随 wheel 分发；
           命中时打 WARNING，因为规则内容是虚构的）；
        4. 回退到仓库根 `data/standards/mock`（不存在，保留为最后兜底）。

        ⚠️ 历史病灶（#48 修复前）：只有第 1 条 ⇒ pip 装完 `<site-packages>/data/standards`
        不存在 ⇒ 规范匹配整块静默为空（只一行 WARNING）。第 2 条就是为堵这个洞。
        """
        override = os.environ.get("STANDARDS_DATA_DIR", "").strip()
        if override:
            return Path(override)

        here = Path(__file__).parent  # src/knowledge
        candidates = [
            # 1) 源码检出 / editable：仓库根 data/standards/production
            here.parent.parent / "data" / "standards" / "production",
            # 2) wheel 安装态：force-include 打进 src/data/standards/production
            here.parent / "data" / "standards" / "production",
        ]
        for production_dir in candidates:
            if production_dir.exists() and any(production_dir.glob("*_standards.json")):
                return production_dir
        # 3) 合成样例库：**公开仓里唯一可用的库**，随 wheel 分发（见 hatch_build.py）。
        #    放在 production 之后是有意的——真实库优先，样例只在没有真实库时兜底。
        #    没有这一条的话，公开仓装完会落到第 4 条的 mock（不存在）⇒ 规范匹配为空。
        example_candidates = [
            here.parent.parent / "data" / "standards" / "example",
            here.parent / "data" / "standards" / "example",
        ]
        for example_dir in example_candidates:
            if example_dir.exists() and any(example_dir.glob("*_standards.json")):
                logger.warning(
                    f"未找到真实规范库，回退到合成样例库: {example_dir}"
                    r"（规则内容为虚构，仅供跑通链路；真实库请用 STANDARDS_DATA_DIR 指向）"
                )
                return example_dir
        # 4) 回退 mock（仅源码检出有意义）
        return here.parent.parent / "data" / "standards" / "mock"

    def _load_all(self) -> None:
        if not self._data_dir.exists():
            logger.warning(
                f"规范数据目录不存在: {self._data_dir}"
                "（安装态请用 STANDARDS_DATA_DIR 指向规范库目录，否则规范匹配为空）"
            )
            return

        for json_file in self._data_dir.glob("*_standards.json"):
            self._load_category_file(json_file)

    def _load_category_file(self, file_path: Path) -> int:
        try:
            with file_path.open(encoding="utf-8") as f:
                data = json.load(f)

            category_id = data.get("category", file_path.stem.replace("_standards", ""))
            category_name = data.get("name", category_id)
            category_desc = data.get("description", "")

            rules = []
            for rule_data in data.get("rules", []):
                rule = StandardRule(
                    id=rule_data.get("id", ""),
                    category=category_id,
                    subcategory=normalize_radicals(rule_data.get("subcategory", "")),
                    title=normalize_radicals(rule_data.get("title", "")),
                    content=normalize_radicals(rule_data.get("content", "")),
                    level=rule_data.get("level", "推荐"),
                    code=rule_data.get("code", ""),
                    examples=rule_data.get("examples", []),
                )
                rules.append(rule)
                self._rules_index[rule.id] = rule

            category = StandardCategory(
                id=category_id,
                name=category_name,
                description=category_desc,
                rules=rules,
            )
            self._register_category(category, file_path)

            logger.info(f"加载规范类别: {category_id}, 规则数: {len(rules)}")
            return len(rules)

        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
            # **只**把"这个文件读不到 / 编码坏了 / 不是合法 JSON"当可跳过：
            # 那是环境或数据文件本身的问题，降级成"跳过该文件"并返回 0 是合理的
            # （例如交付包里少一份可选库、某份文件被存成了 GBK）。
            #
            # `UnicodeDecodeError` 必须显式列出：它是 `ValueError` 的子类、
            # **不是** `OSError` 的子类（实测 MRO：UnicodeDecodeError → UnicodeError
            # → ValueError）。漏了它，一份非 UTF-8 的规范文件会当场崩溃整个装载，
            # 而不是像"读不到"那样被跳过（Delphi 走查反复指出的边界）。
            logger.error(f"加载规范文件失败 {file_path}: {e}")
            return 0
        # 其余异常（KeyError / TypeError / AttributeError / ValueError …）**一律穿透**：
        # 它们意味着数据形状不对或规则 id 撞车，降级成"跳过"就等于把"有条文被丢弃"
        # 伪装成"这个文件有点小问题"，而返回值 0 又让上层以为空类别是正常结果。
        # Delphi 走查 TC-02：原来这里是 `except Exception`，把这两类混在一起了。

    def _register_category(self, category: StandardCategory, file_path: Path) -> None:
        """登记一个类别；**同 id 时合并规则，不覆盖**。

        原实现是 `self._categories[category_id] = category`：两个规范文件声明同一个
        `category` 时，后加载的那份把先加载的**整类替换掉**，并且不打任何日志。
        实测（2026-12-02，Delphi 走查 AR-01）：一个 5 条 + 一个 7 条、同 `category`
        的文件，装载后只剩 5 条 —— 7 条**静默消失**，而测试只看"条数够不够"时未必发现。

        规范库是多文件、多分册的：`database_design` 这类名字很容易被两个来源同时使用，
        所以这里必须 fail-loud。规则 id 全局唯一（契约要求 `id == code`），合并安全。
        """
        existing = self._categories.get(category.id)
        if existing is None:
            self._categories[category.id] = category
            return
        self._categories[category.id] = self._merge_category(existing, category, file_path)

    @staticmethod
    def _merge_category(
        existing: StandardCategory, incoming: StandardCategory, file_path: Path
    ) -> StandardCategory:
        """把同 id 的后加载类别并入先加载者；重复规则 id 只保留先加载那份并告警。"""
        known = {rule.id for rule in existing.rules}
        _reject_duplicate_ids(incoming, known, file_path)
        merged = StandardCategory(
            id=existing.id,
            name=existing.name,
            description=existing.description,
            rules=existing.rules + [rule for rule in incoming.rules if rule.id not in known],
        )
        logger.warning(
            f"规范类别 {existing.id} 被多个文件声明（{file_path.name} 与已加载的一份），"
            f"已合并为 {len(merged.rules)} 条规则，而不是覆盖"
        )
        return merged

    def load_category(self, category_id: str) -> StandardCategory | None:
        """加载指定类别"""
        return self._categories.get(category_id)

    def get_all_categories(self) -> list[StandardCategory]:
        """获取所有规范类别"""
        return list(self._categories.values())

    def get_rule(self, rule_id: str) -> StandardRule | None:
        """根据ID获取规则"""
        return self._rules_index.get(rule_id)

    def search_rules(self, keyword: str) -> list[StandardRule]:
        """按关键字搜索规则"""
        keyword_lower = keyword.lower()
        results = []
        for rule in self._rules_index.values():
            if (
                keyword_lower in rule.title.lower()
                or keyword_lower in rule.content.lower()
                or keyword_lower in rule.subcategory.lower()
            ):
                results.append(rule)
        return results

    def get_rules_by_level(self, level: str) -> list[StandardRule]:
        """按级别获取规则"""
        return [rule for rule in self._rules_index.values() if rule.level == level]

    def get_rules_by_subcategory(self, category: str, subcategory: str) -> list[StandardRule]:
        """按类别和子类别获取规则"""
        return [
            rule
            for rule in self._rules_index.values()
            if rule.category == category and rule.subcategory == subcategory
        ]

    def get_total_rules_count(self) -> int:
        """获取规则总数"""
        return len(self._rules_index)

    def reload(self) -> None:
        """重新加载所有规范"""
        self._categories.clear()
        self._rules_index.clear()
        self._load_all()
