"""
故障聚类分析 - 完整流程
从Excel读取故障单号 -> API获取原始信息 -> LLM深度分析 -> Embedding -> 聚类 -> 报告
"""

import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))

import numpy as np
import pandas as pd

from src.analyzer.llm_provider import OpenAILLMProvider
from src.api.client import APIClient
from src.clustering.analyzer import ClusterAnalyzer
from src.config.manager import ConfigManager
from src.embedding.generator import EmbeddingGenerator

SYSTEM_PROMPT = """你是一个专业的软件故障分析专家，擅长分析软件缺陷的根本原因。
请根据故障的原始信息（需求、设计、代码等）进行深度分析，
不要依赖人工填写的复盘结论，独立给出根因分析。"""

ANALYSIS_PROMPT = """请分析以下故障的根本原因，独立给出分析结论：

故障ID: {task_id}
标题: {title}
需求信息: {requirement}
设计信息: {design}
开发信息: {development}
测试信息: {testing}

请按以下JSON格式输出分析结果：
{{
    "root_cause_category": "根因分类（如：需求遗漏、设计缺陷、代码bug、配置错误等）",
    "root_cause_detail": "详细根因描述",
    "affected_stage": "受影响的阶段（需求/设计/开发/测试/生产）",
    "severity": "严重程度（高/中/低）",
    "suggestion": "改进建议"
}}

请只输出JSON，不要其他内容。"""


def _section_content(section: Any) -> str:
    """任务某一阶段（需求/设计/开发/测试/生产）的正文；该阶段缺失给空串。"""
    return section.content if section else ""


def _task_to_info(task: Any) -> dict:
    """把 API 返回的 task 对象摊平成记录 dict（五个阶段正文各取 content）。"""
    return {
        "task_id": task.task_id,
        "title": task.title,
        "description": task.description,
        "requirement": _section_content(task.requirement),
        "design": _section_content(task.design),
        "development": _section_content(task.development),
        "testing": _section_content(task.testing),
        "production": _section_content(task.production),
    }


def _llm_analysis_text(task_info: dict, llm_result: dict) -> str:
    """有 LLM 结论时的分析文本：标题 + 根因分类 + 根因详情。"""
    return (
        f"{task_info['title']} {llm_result.get('root_cause_category', '')} "
        f"{llm_result.get('root_cause_detail', '')}"
    )


def _fallback_analysis_text(task_info: dict) -> str:
    """无 LLM 结论时的分析文本：标题 + 需求正文 + 开发正文。"""
    return (
        f"{task_info['title']} {task_info.get('requirement', '')} "
        f"{task_info.get('development', '')}"
    )


def _analysis_text(task_info: dict, llm_result: dict | None) -> str:
    """待嵌入的分析文本（有 LLM 结论优先用结论）。"""
    if llm_result:
        return _llm_analysis_text(task_info, llm_result)
    return _fallback_analysis_text(task_info)


class FaultAnalyzer:
    def __init__(self, config: Any):
        self.config = config
        self.embedding_gen = EmbeddingGenerator(
            provider=config.embedding.provider,
            model=config.embedding.model,
            api_key=config.embedding.api_key,
            base_url=config.embedding.base_url,
        )
        self.cluster_analyzer = ClusterAnalyzer(
            algorithm=config.clustering.algorithm,
            min_cluster_size=config.clustering.min_cluster_size,
            min_samples=config.clustering.min_samples,
            metric=config.clustering.metric,
        )
        self.api_client = None
        self.llm_provider = None

    def init_api_client(self, base_url: str, token: str, timeout: int, api_path_prefix: str):
        """初始化API客户端"""
        self.api_client = APIClient(
            base_url=base_url,
            token=token,
            timeout=timeout,
            api_path_prefix=api_path_prefix,
        )

    def init_llm_provider(self) -> bool:
        """初始化LLM Provider。

        #28：不再按 `config.llm.provider` 分支——该字段已从 `LLMConfig` 删除，
        因为生产路径 `src/analyzer/llm_provider.py::create_llm_provider()` 从不读它
        （一律返回 `OpenAILLMProvider`，端点只由 `base_url` 决定）。本脚本原先按
        provider 硬编三套端点，与生产路径**行为不一致**：同一份配置在这里指向
        智谱、在 CLI 里指向 `base_url`。现统一为"端点来自 `llm.base_url`"，
        与 `create_llm_provider()` 同口径。
        """
        if not self.config.llm.api_key:
            return False

        self.llm_provider = OpenAILLMProvider(
            api_key=self.config.llm.api_key,
            model=self.config.llm.model,
            base_url=self.config.llm.base_url,
            temperature=self.config.llm.temperature,
            max_tokens=self.config.llm.max_tokens,
        )
        return True

    async def fetch_task_from_api(self, task_id: int) -> dict | None:
        """从API获取任务原始信息（任一步失败都返回 None，不抛）。"""
        if not self.api_client:
            return None
        try:
            async with self.api_client:
                task = await self.api_client.get_task(task_id)
        except Exception as e:
            print(f"    [API错误] Task {task_id}: {e}")
            return None
        return _task_to_info(task) if task else None

    async def analyze_with_llm(self, task_info: dict) -> dict | None:
        """使用LLM进行深度分析"""
        if not self.llm_provider:
            return None

        try:
            user_prompt = ANALYSIS_PROMPT.format(
                task_id=task_info.get("task_id", ""),
                title=task_info.get("title", ""),
                requirement=task_info.get("requirement", ""),
                design=task_info.get("design", ""),
                development=task_info.get("development", ""),
                testing=task_info.get("testing", ""),
            )

            result = await self.llm_provider.generate(SYSTEM_PROMPT, user_prompt)

            import json
            import re

            json_match = re.search(r"\{.*\}", result, re.DOTALL)
            if json_match:
                return json.loads(json_match.group())
        except Exception as e:
            print(f"    [LLM错误] Task {task_info.get('task_id')}: {e}")

        return None

    async def generate_embedding(self, text: str) -> list[float] | None:
        """生成embedding"""
        try:
            return await self.embedding_gen.embed_text(text)
        except Exception as e:
            print(f"    [Embedding错误]: {e}")
            return None

    def _init_all(self) -> bool:
        """[1/4] 初始化 API / LLM 两个客户端，返回 LLM 是否可用。"""
        print("\n[1/4] 初始化组件...")
        self.init_api_client(
            base_url=self.config.api.base_url,
            token=self.config.api.api_key,
            timeout=self.config.api.timeout,
            api_path_prefix=self.config.api.api_path_prefix,
        )
        llm_available = self.init_llm_provider()
        print("    API客户端: 已初始化")
        print(f"    LLM服务: {'可用' if llm_available else '不可用'}")
        return llm_available

    async def _one_task(self, task_id: int, llm_available: bool) -> dict:
        """[2/4] 单张故障单：取原始信息 → 可选 LLM 分析 → 生成 embedding。"""
        print(f"    处理故障单: {task_id}")
        task_info = await self._task_info_or_stub(task_id)
        llm_result = await self._maybe_llm(task_info, llm_available)
        if llm_result:
            task_info["llm_analysis"] = llm_result
        await self._attach_embedding(task_info, llm_result)
        return task_info

    async def _task_info_or_stub(self, task_id: int) -> dict:
        """取原始信息；取不到时退化成带错误说明的占位记录（流程继续跑）。"""
        task_info = await self.fetch_task_from_api(task_id)
        if task_info:
            return task_info
        return {
            "task_id": task_id,
            "title": f"故障单 {task_id}",
            "error": "无法获取原始信息",
        }

    async def _maybe_llm(self, task_info: dict, llm_available: bool) -> dict | None:
        """启用 LLM 时才分析；未启用返回 None。"""
        if not llm_available:  # 启用LLM分析
            return None
        print("    -> LLM分析中...")
        return await self.analyze_with_llm(task_info)

    async def _attach_embedding(self, task_info: dict, llm_result: dict | None) -> None:
        analysis_text = _analysis_text(task_info, llm_result)
        embedding = await self.generate_embedding(analysis_text)
        task_info["analysis_text"] = analysis_text
        task_info["embedding"] = embedding

        if llm_result:
            print(f"    -> 根因: {llm_result.get('root_cause_category', 'N/A')}")
        print(f"    -> Embedding: {'OK' if embedding else '失败'}")

    def _label_valid(self, valid_tasks: list[dict]) -> list[dict]:
        """对有 embedding 的单子跑聚类并写回 cluster；空入参直接返回空。

        无有效单子时**不调 fit_predict**——这是原实现的早退语义，HDBSCAN 对空数组
        会抛异常，所以这个分支不是"优化"而是必需。
        """
        if not valid_tasks:
            return []
        embeddings_array = np.array([t["embedding"] for t in valid_tasks])
        cluster_result = self.cluster_analyzer.fit_predict(embeddings_array)
        for i, task in enumerate(valid_tasks):
            task["cluster"] = int(cluster_result.labels[i])
        return valid_tasks

    def _assign_clusters(self, results: list[dict]) -> None:
        """[3/4] 对有 embedding 的单子做聚类，其余标 -1。"""
        print("\n[3/4] 执行聚类分析...")
        labeled = self._label_valid(_with_embedding(results))
        if not labeled:
            _mark_unclustered(results)
        print(f"    聚类数量: {_cluster_count(labeled)}")

    async def analyze(self, task_ids: list[int]) -> list[dict]:
        """完整分析流程（[1/4]→[2/4]→[3/4]，报告由调用方另出）。"""
        llm_available = self._init_all()
        print("\n[2/4] 获取故障原始信息...")
        results = [await self._one_task(tid, llm_available) for tid in task_ids]
        self._assign_clusters(results)
        return results


def _with_embedding(results: list[dict]) -> list[dict]:
    return [t for t in results if t.get("embedding") is not None]


def _mark_unclustered(results: list[dict]) -> None:
    for task in results:
        task["cluster"] = -1


def _cluster_count(labeled: list[dict]) -> int:
    return len({t["cluster"] for t in labeled})


def _group_by_cluster(tasks: list[dict]) -> dict[int, list[dict]]:
    """按 cluster 分组（保持首次出现顺序）。"""
    clusters: dict[int, list[dict]] = {}
    for task in tasks:
        clusters.setdefault(task.get("cluster", -1), []).append(task)
    return clusters


def _overview_lines(results: list[dict], valid_tasks: list[dict]) -> list[str]:
    """一、分析概览。"""
    lines = [
        "# 故障聚类分析详细报告",
        "",
        "## 一、分析概览",
        "",
        f"- 总故障数: {len(results)}",
        f"- 有效分析数: {len(valid_tasks)}",
    ]
    if valid_tasks:
        lines.append(f"- 聚类数量: {len(_group_by_cluster(valid_tasks))}")
    else:
        lines.append("- 聚类数量: 0 (embedding失败)")
    lines += ["", "## 二、每个故障的详细分析", ""]
    return lines


def _llm_table(analysis: dict) -> list[str]:
    """LLM 深度分析五维表格。"""
    return [
        "| 分析维度 | 内容 |",
        "|---------|------|",
        f"| 根因分类 | {analysis.get('root_cause_category', 'N/A')} |",
        f"| 根因详情 | {analysis.get('root_cause_detail', 'N/A')} |",
        f"| 受影响阶段 | {analysis.get('affected_stage', 'N/A')} |",
        f"| 严重程度 | {analysis.get('severity', 'N/A')} |",
        f"| 改进建议 | {analysis.get('suggestion', 'N/A')} |",
    ]


def _llm_lines(task: dict) -> list[str]:
    """**LLM深度分析** 段：有结论出表格，无结论出一行说明。"""
    if not task.get("llm_analysis"):
        return ["**LLM深度分析**: 否 (API不可用或失败)"]
    return ["**LLM深度分析**: 是", "", *_llm_table(task["llm_analysis"])]


def _info_block(label: str, text: str) -> list[str]:
    """一条前 200 字的信息块；无内容返回空列表（整段不输出）。"""
    if not text:
        return []
    return ["", f"**{label}**: {text[:200]}..."]


def _task_lines(task: dict) -> list[str]:
    """单个故障的整段（标题 / LLM 分析 / 需求 / 开发 / 所属聚类 / 分隔线）。"""
    lines = [
        f"### 故障单 #{task.get('task_id')}",
        "",
        f"**标题**: {task.get('title', 'N/A')[:200]}",
        "",
    ]
    lines += _llm_lines(task)
    lines += _info_block("需求信息", task.get("requirement", ""))
    lines += _info_block("开发信息", task.get("development", ""))
    lines += ["", f"**所属聚类**: {task.get('cluster', -1)}", "", "---", ""]
    return lines


def _cluster_rows(clusters: dict[int, list[dict]]) -> list[str]:
    """三、聚类结果汇总表的行。"""
    rows: list[str] = []
    for cid in sorted(clusters):
        tasks = clusters[cid]
        categories = {
            t["llm_analysis"].get("root_cause_category", "N/A")
            for t in tasks
            if t.get("llm_analysis")
        }
        rows.append(f"| {cid} | {len(tasks)} | {', '.join(categories) if categories else '-'} |")
    return rows


def _summary_section(valid_tasks: list[dict]) -> list[str]:
    """三、聚类结果汇总（无有效单子时只有表头）。"""
    lines = [
        "## 三、聚类结果汇总",
        "",
        "| 聚类ID | 故障数量 | 根因分类 |",
        "|--------|----------|----------|",
    ]
    if valid_tasks:
        lines += _cluster_rows(_group_by_cluster(valid_tasks))
    return lines


def generate_report(results: list[dict], output_path: Path):
    """生成Markdown报告。"""
    valid_tasks = [t for t in results if t.get("embedding")]
    report = _overview_lines(results, valid_tasks)
    for task in sorted(valid_tasks, key=lambda x: x.get("cluster", -1)):
        report += _task_lines(task)
    report += _summary_section(valid_tasks)
    report_text = "\n".join(report)
    output_path.write_text(report_text, encoding="utf-8")
    return report_text


async def main():
    print("=" * 80)
    print("故障聚类分析 - 完整流程")
    print("=" * 80)

    print("\n[0/4] 读取故障单号...")
    df = pd.read_excel("故障单列表.xlsx")
    task_ids = df["缺陷单号"].head(10).tolist()
    print(f"    共读取 {len(task_ids)} 个故障单")

    print("\n[配置信息]")
    config_manager = ConfigManager()
    config = config_manager.get_config()
    print(f"    API: {config.api.base_url}")
    print(f"    Embedding: {config.embedding.provider} / {config.embedding.model}")
    print(f"    LLM: {config.llm.base_url or '(未配置端点)'} / {config.llm.model}")

    analyzer = FaultAnalyzer(config)
    results = await analyzer.analyze(task_ids)

    print("\n[4/4] 生成报告...")
    output_dir = Path("./output")
    output_dir.mkdir(exist_ok=True)
    report_path = output_dir / "fault_clustering_with_llm.md"

    report_text = generate_report(results, report_path)

    print(f"\n报告已保存到: {report_path}")
    print("\n" + "=" * 80)
    print(report_text)
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())
