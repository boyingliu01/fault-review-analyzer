"""异步任务执行器（S2）：worker-pool + cancel 三态 + 惰性 pipeline 实例。

design.md §4.1：
- 每 job 一个 asyncio.Queue，N 个 worker（N = min(job_max_concurrency, 待跑单数)）
- 全局 asyncio.Semaphore(job_max_concurrency) 跨 job 限流 LLM 资源
- cancel 三态归属：在途单跑完按正常结果处理；已领取未启动/未领取单置 skipped
- 每 job 独立 pipeline 实例、惰性创建（m13）；job 终态后关闭
- 复用 run_single（不用 run_batch——一次性 gather 无法取消）

DB 写入为快操作（同步）；批量 result_json 的重序列化在 S4 经 to_thread 处理。
"""

import asyncio
import json
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, ClassVar, Protocol

from loguru import logger

from src.analyzer.pipeline import PipelineResult
from src.api import job_store
from src.api.job_store import Job, JobStore, JobTask
from src.core.report_models import BatchReviewReport, BatchReviewTaskEntry
from src.publish.models import EmptyConclusionError
from src.publish.template import render_conclusion
from src.report.batch_render import export_batch_summary_xlsx, render_batch_review_report
from src.utils.logger import use_correlation_id
from src.utils.report_url import review_report_url


class PipelineLike(Protocol):
    """job_runner 依赖的最小 pipeline 接口（便于测试注入）。"""

    async def run_single(
        self, task_id: int, *, incident_context: dict[str, Any] | None = None
    ) -> PipelineResult: ...

    async def close(self) -> None: ...


FinalizeCallback = Callable[[str], None]
# delphi R1-A1：受理 options 传入工厂（design §2.4"调用方可显式降配"契约接线）
PipelineFactory = Callable[[dict[str, Any]], PipelineLike]

JOB_OUTPUT_ROOT: Path = Path("./output/jobs")
# 单条 result_json 上限 2MB（design.md §4.7），超限降级
_RESULT_JSON_LIMIT: int = 2 * 1024 * 1024

# 结论序列化字段完整清单（design.md §4.7，M2 修复）
_CONCLUSION_FIELDS: tuple[str, ...] = (
    "labels",
    "root_causes",
    "deep_root_causes",
    "violations",
    "standard_matches",
    # #64：空条款的**成因**必须跟着结论走，否则异步任务产物渲染时这一节整块消失
    "standards_match_mode",
    "improvements",
    "code_change_analysis",
    "delphi_review",
    "conclusion_review",
    "image_evidence",
    "cluster_id",
    "report",
)


def _serialize_conclusion(result: PipelineResult) -> dict[str, Any]:
    return {name: getattr(result, name) for name in _CONCLUSION_FIELDS}


def _json_size(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _has_deep_root_cause(result: PipelineResult) -> bool:
    """深度根因是否真有内容。

    m2: `deep_root_causes` 是 asdict 产出的 dict（本身恒非空），所以判的是
    里面 `"deep_root_causes"` 那个列表是否非空（实际结构，测试固化）。
    形态不符（非 dict / 键缺失 / 非 list）一律按"没有"处理。
    """
    deep = result.deep_root_causes
    if not isinstance(deep, dict):
        return False
    deep_list = deep.get("deep_root_causes")
    return isinstance(deep_list, list) and bool(deep_list)


def _passes_quality_gate(result: PipelineResult) -> bool:
    """M6 质量闸：error 为空且 report 非空，且根因信号非空（普通或深度任一）。"""
    if result.error or not result.report:
        return False
    return bool(result.root_causes) or _has_deep_root_cause(result)


def _atomic_write_text(path: Path, content: str) -> None:
    """m8 原子写：临时文件 + replace。"""
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    tmp_path.replace(path)


class JobRunner:
    """受理任务执行器：submit → workers → 终态判定 → finalize 回调。"""

    def __init__(
        self,
        store: JobStore,
        pipeline_factory: PipelineFactory,
        job_max_concurrency: int = 10,
        on_finalize: FinalizeCallback | None = None,
        output_root: Path = JOB_OUTPUT_ROOT,
    ) -> None:
        self._store = store
        self._pipeline_factory = pipeline_factory
        self._concurrency = max(1, job_max_concurrency)
        self._semaphore = asyncio.Semaphore(self._concurrency)
        self._on_finalize = on_finalize
        self._output_root = output_root
        self._active_tasks: set[asyncio.Task[None]] = set()
        self._cancel_requested: set[str] = set()
        # 活跃 supervisor 清单（delphi R1-B1：cancel 需判断是否有消费者）
        self._supervisors: set[str] = set()
        self._pipelines: dict[str, PipelineLike] = {}
        self._pipeline_locks: dict[str, asyncio.Lock] = {}
        self._closed = False

    # ---------- 入口 ----------

    def _pending_task_ids(self, job_id: str) -> list[int]:
        """该 job 还处于 pending 的单号（保持 store 给出的顺序）。"""
        return [
            task.task_id
            for task in self._store.get_job_tasks(job_id)
            if task.status == job_store.TASK_PENDING
        ]

    def _all_skipped(self, job_id: str) -> bool:
        """是否"全部单都已 skipped"（且至少有一单）。

        delphi R1-B2：恢复"全部单已 skipped 的 pending job"（cancel 后崩溃）
        应落 cancelled 而非 failed/completed；全 skipped 只可能源于取消。
        """
        counts = self._store.get_task_counts(job_id)
        total_tasks = sum(counts.values())
        return total_tasks > 0 and counts.get(job_store.TASK_SKIPPED, 0) == total_tasks

    def _start_workers(self, job_id: str, pending_ids: list[int], job: Any) -> None:
        """起 worker 组 + supervisor（sentinel 数量 = worker 数，每个 worker 收到即退出）。"""
        queue: asyncio.Queue[int | None] = asyncio.Queue()
        for task_id in pending_ids:
            queue.put_nowait(task_id)
        worker_count = min(self._concurrency, len(pending_ids))
        workers = [
            asyncio.create_task(
                self._worker(
                    job_id, queue, job.options_digest, job.incident_meta or {}, job.options
                )
            )
            for _ in range(worker_count)
        ]
        for _ in workers:
            queue.put_nowait(None)  # sentinel：worker 收到后退出
        supervisor = asyncio.create_task(self._supervise(job_id, workers))
        self._supervisors.add(job_id)
        self._track(supervisor)

    async def submit(self, job_id: str) -> None:
        """受理/恢复入口：未完成单入队并启动 worker。

        全部单已终态时直接 finalize（恢复"终态导出窗口"场景，M8.3）。
        """
        if self._closed:
            raise RuntimeError("JobRunner is closed")
        job = self._store.get_job(job_id)
        if job is None:
            raise ValueError(f"job not found: {job_id}")
        # #12：job 才是这个"一次执行"的所有者，而 job_id 已是它的对外标识（状态端点、
        # 下载 URL 都用它）——直接拿它当 correlation_id，日志与 API 响应不需要对照表就能 join。
        # 绑在 submit 而不是 _run_task：`asyncio.create_task` 在创建时复制当前上下文，
        # 因此 worker / supervisor / finalize / 终态导出的全部日志都归到同一个 id 下；
        # 逐单粒度仍由 logger 里已有的 task_id 字段承载。
        with use_correlation_id(job_id):
            pending_ids = self._pending_task_ids(job_id)
            if not pending_ids:
                await self._finalize_job(
                    job_id, cancelled=self._all_skipped(job_id) or self._is_cancelled(job_id)
                )
                return
            self._store.update_job_status(job_id, job_store.JOB_RUNNING)
            self._start_workers(job_id, pending_ids, job)

    async def cancel(self, job_id: str) -> bool:
        """取消：未领取单置 skipped；在途单由 worker 复查取消标志后跳过启动。

        返回 True = 已受理（存在活跃 supervisor 消费取消标志，终态由 supervisor 落）；
        False = job 不存在/已终态/本 runner 无活跃 supervisor（delphi R1-B1：
        导出失败自愈等场景 _cancel_requested 无人消费会永久悬挂），调用方应直接落终态。
        """
        job = self._store.get_job(job_id)
        if job is None or job.status in job_store.JOB_TERMINAL_STATUSES:
            return False
        if job_id not in self._supervisors:
            return False
        self._cancel_requested.add(job_id)
        self._store.skip_unstarted_tasks(job_id)
        return True

    async def drain(self) -> None:
        """测试钩子：等待全部活跃 worker / supervisor 完成。"""
        tasks = [task for task in list(self._active_tasks) if not task.done()]
        if tasks:
            await asyncio.gather(*tasks)

    async def _drain_active_tasks(self, drain_timeout: float) -> None:
        """限时等待活跃任务；超时的部分取消并等它们真的收尾。

        取消后必须 `gather(return_exceptions=True)` 把 CancelledError 收掉，
        否则关停会在事件循环关闭时冒出 "Task was destroyed but it is pending"。
        空集合上 `gather()` 立即返回，所以不需要额外判空。
        """
        tasks = [task for task in list(self._active_tasks) if not task.done()]
        if not tasks:
            return
        _done, pending = await asyncio.wait(tasks, timeout=drain_timeout)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    async def _close_pipelines_quietly(self) -> None:
        """兜底关闭残留 pipeline 实例（单个失败只记类别，不阻断其余关闭）。"""
        remaining = list(self._pipelines.values())
        self._pipelines.clear()
        self._pipeline_locks.clear()
        for pipeline in remaining:
            try:
                await pipeline.close()
            except Exception as error:
                logger.bind(exception_type=type(error).__name__).warning(
                    "JobRunner shutdown: pipeline close failed"
                )

    async def shutdown(self, drain_timeout: float = 10.0) -> None:
        """lifespan 关闭：限时等待活跃 job，兜底关闭残留 pipeline 实例（M5）。

        delphi R1-A2/C：原无界 drain 在千单批量下可阻塞关停小时级；超时后取消
        剩余 supervisor——未完成单保持 pending/running，由下次启动恢复接管（M8）。
        """
        self._closed = True
        await self._drain_active_tasks(drain_timeout)
        await self._close_pipelines_quietly()

    # ---------- 内部 ----------

    def _track(self, task: asyncio.Task[None]) -> None:
        self._active_tasks.add(task)
        task.add_done_callback(self._active_tasks.discard)

    def _is_cancelled(self, job_id: str) -> bool:
        return job_id in self._cancel_requested

    def _skip_if_cancelled(self, job_id: str, task_id: int) -> bool:
        """已请求取消 ⇒ 把该单标记 skipped 并返回 True（调用方应 continue）。

        m6：取号后与**信号量获取后**各复查一次 —— 后者是因为排队等信号量期间
        可能收到取消，只查一次会把已取消的 job 又跑下去。
        """
        if not self._is_cancelled(job_id):
            return False
        self._store.update_job_task(job_id, task_id, status=job_store.TASK_SKIPPED)
        return True

    async def _handle_queue_item(
        self,
        job_id: str,
        item: int | None,
        options_digest: str,
        incident_meta: dict[int, dict[str, Any]],
        options: dict[str, Any],
    ) -> None:
        """处理一个队列项；`None` 是 sentinel（worker 收到即退出）。"""
        if item is None:
            return
        if self._skip_if_cancelled(job_id, item):
            return
        async with self._semaphore:
            if self._skip_if_cancelled(job_id, item):
                return
            await self._run_task(job_id, item, options_digest, incident_meta, options)

    async def _worker(
        self,
        job_id: str,
        queue: asyncio.Queue[int | None],
        options_digest: str,
        incident_meta: dict[int, dict[str, Any]],
        options: dict[str, Any],
    ) -> None:
        """从队列取单执行，直到收到 sentinel（`None`）。"""
        while True:
            item = await queue.get()
            try:
                await self._handle_queue_item(job_id, item, options_digest, incident_meta, options)
            finally:
                queue.task_done()
            if item is None:
                return

    async def _supervise(self, job_id: str, workers: list[asyncio.Task[None]]) -> None:
        results = await asyncio.gather(*workers, return_exceptions=True)
        crashed = [result for result in results if isinstance(result, BaseException)]
        if crashed:
            # delphi R1-A4/B3：worker 崩溃兜底把残留 pending/running 单置 failed，
            # 防止终态 job 静默缺单（totals 与 total 失真）
            self._store.fail_unfinished_tasks(
                job_id, f"worker crashed: {type(crashed[0]).__name__}: {crashed[0]}"
            )
        for result in crashed:
            logger.bind(
                job_id=job_id,
                exception_type=type(result).__name__,
                exception_message=str(result)[:200],
            ).error("Job worker crashed")
        await self._finalize_job(job_id, cancelled=self._is_cancelled(job_id))

    @staticmethod
    def _terminal_status(counts: dict[str, int], *, cancelled: bool) -> str:
        """终态判定，**判定顺序即优先级**：

        cancelled（外部取消）> 一单都没成功 ⇒ failed > 部分成功 ⇒ completed_with_errors
        > 全成功 ⇒ completed。
        """
        if cancelled:
            return job_store.JOB_CANCELLED
        completed = counts.get(job_store.TASK_COMPLETED, 0)
        if completed == 0:
            return job_store.JOB_FAILED
        if completed < sum(counts.values()):
            return job_store.JOB_COMPLETED_WITH_ERRORS
        return job_store.JOB_COMPLETED

    def _release_job(self, job_id: str) -> None:
        """摘除活跃标记并异步关闭该 job 的 pipeline（导出失败早退与正常收尾共用）。

        摘除活跃标记是必须的：否则 `cancel()` 会误判"存在活跃 supervisor"而返回 True
        （假 202，取消标志无人消费、job 悬挂至重启），与 cancel docstring 声称覆盖的
        "导出失败自愈"场景矛盾；pipeline 不关则反复导出失败时实例滞留泄漏。
        """
        self._supervisors.discard(job_id)
        self._cancel_requested.discard(job_id)
        pipeline = self._pipelines.pop(job_id, None)
        self._pipeline_locks.pop(job_id, None)
        if pipeline is not None:
            self._track(asyncio.create_task(self._close_pipeline(pipeline)))

    async def _finalize_job(self, job_id: str, *, cancelled: bool) -> None:
        """终态判定 + 终态导出（导出先行）+ 状态写入 + pipeline 关闭 + finalize 回调。

        导出在线程池执行（openpyxl/JSON 序列化可达秒级，防阻塞事件循环）；
        导出失败时 job 停留 running（不入终态、不回调），重启恢复自愈补导出（M8.3）。
        """
        terminal = self._terminal_status(self._store.get_task_counts(job_id), cancelled=cancelled)
        try:
            await asyncio.to_thread(self._export_job_outputs, job_id, terminal_status=terminal)
        except Exception as error:
            logger.bind(job_id=job_id, exception_type=type(error).__name__).error(
                "Final export failed; job stays running for recovery"
            )
            # delphi R2-B1（Major-a）：导出失败早退同样摘除活跃标记并关闭 pipeline。
            # job 留 running 由重启恢复接管（M8）：恢复重置任务后重新 submit/finalize。
            self._release_job(job_id)
            return

        # delphi R1-B1：supervisor 退出先摘除活跃标记，后续 cancel 返回 False
        # 走路由 fallback 直接落终态（导出失败自愈场景同理）；A3：终态写入带守卫，
        # 多实例/恢复场景重复 finalize 不覆盖已落终态
        self._supervisors.discard(job_id)
        self._store.update_job_status(job_id, terminal, allow_terminal_override=False)

        pipeline = self._pipelines.pop(job_id, None)
        self._pipeline_locks.pop(job_id, None)
        if pipeline is not None:
            self._track(asyncio.create_task(self._close_pipeline(pipeline)))
        self._cancel_requested.discard(job_id)
        if self._on_finalize is not None:
            self._on_finalize(job_id)

    async def _close_pipeline(self, pipeline: PipelineLike) -> None:
        try:
            await pipeline.close()
        except Exception as error:
            logger.bind(exception_type=type(error).__name__).warning(
                "Pipeline close failed after job finalized"
            )

    async def _get_pipeline(self, job_id: str, options: dict[str, Any]) -> PipelineLike:
        """惰性创建（m13）：每 job 仅创建一次，实例隔离（M5）。

        delphi R1-A1：受理 options 传入工厂，实现 design §2.4 降配契约。
        """
        lock = self._pipeline_locks.setdefault(job_id, asyncio.Lock())
        async with lock:
            pipeline = self._pipelines.get(job_id)
            if pipeline is None:
                pipeline = self._pipeline_factory(options)
                self._pipelines[job_id] = pipeline
            return pipeline

    def _fail_task(self, job_id: str, task_id: int, error: BaseException) -> None:
        """把单置 failed 并记下内部错误（任务级崩溃用）。"""
        self._store.update_job_task(
            job_id,
            task_id,
            status=job_store.TASK_FAILED,
            error=f"internal error: {type(error).__name__}: {error}",
        )

    async def _run_and_fetch_result(
        self,
        job_id: str,
        task_id: int,
        incident_meta: dict[int, dict[str, Any]],
        options: dict[str, Any],
    ) -> PipelineResult | None:
        """跑单分析；崩溃时置 failed 并返回 None（调用方直接返回）。

        run_single 生产路径不抛异常（全捕获）；这里是防御第三方 fake/未来变更。
        """
        try:
            pipeline = await self._get_pipeline(job_id, options)
            # S6: 复盘文件关联 Incident 信息按单注入（无 meta 单传 None，行为不变）
            return await pipeline.run_single(task_id, incident_context=incident_meta.get(task_id))
        except Exception as error:
            logger.bind(job_id=job_id, task_id=task_id, exception_type=type(error).__name__).error(
                "Job task crashed"
            )
            self._fail_task(job_id, task_id, error)
            return None

    async def _summarize_or_fail(
        self,
        job_id: str,
        task_id: int,
        options_digest: str,
        result: PipelineResult,
    ) -> dict[str, Any] | None:
        """生成 result_summary 并按质量闸决定是否入结论库；崩溃时置 failed 返回 None。

        M6：空结论**不入库**（LLM 静默失败不得被 reuse 复用），只标 conclusion_quality=empty。
        """
        try:
            summary = self._summarize(result)
            summary["report_url"] = review_report_url(task_id)
            summary["summary"] = self._conclusion_summary_text(result)
            summary["conclusion_source"] = "fresh"
            if _passes_quality_gate(result):
                summary["conclusion_quality"] = "full"
                await self._persist_conclusion(job_id, task_id, options_digest, result)
            else:
                summary["conclusion_quality"] = "empty"
            return summary
        except Exception as error:
            # delphi R1-A4：结果落库阶段崩溃同样置 failed，不留 running 残留单
            logger.bind(job_id=job_id, task_id=task_id, exception_type=type(error).__name__).error(
                "Job task result handling crashed"
            )
            self._fail_task(job_id, task_id, error)
            return None

    async def _run_task(
        self,
        job_id: str,
        task_id: int,
        options_digest: str,
        incident_meta: dict[int, dict[str, Any]],
        options: dict[str, Any],
    ) -> None:
        # delphi R2-B1（Major-b）：CAS 领取（仅 pending → running）。
        # 跨实例场景：非租约实例 cancel fallback 已把单置 skipped，本实例 worker
        # 领取到队列残留单时不得复活（无条件 UPDATE 会让已取消单跑完，取消止损失效）
        if not self._store.claim_task(job_id, task_id):
            logger.bind(job_id=job_id, task_id=task_id).info(
                "Task not claimable (already skipped/terminal); skipping"
            )
            return
        result = await self._run_and_fetch_result(job_id, task_id, incident_meta, options)
        if result is None:
            return
        if result.error:
            self._store.update_job_task(
                job_id, task_id, status=job_store.TASK_FAILED, error=result.error
            )
            return
        summary = await self._summarize_or_fail(job_id, task_id, options_digest, result)
        if summary is None:
            return
        self._store.update_job_task(
            job_id,
            task_id,
            status=job_store.TASK_COMPLETED,
            result_summary=summary,
            conclusion_source="fresh",
        )

    async def _persist_conclusion(
        self, job_id: str, task_id: int, options_digest: str, result: PipelineResult
    ) -> None:
        """结论入库；>2MB 先落盘 report 再写 report_path（m3），剔除正文标 truncated。"""
        payload = _serialize_conclusion(result)
        if _json_size(payload) > _RESULT_JSON_LIMIT:
            report_path = await asyncio.to_thread(
                self._write_report_file, job_id, task_id, result.report
            )
            payload = {
                key: value
                for key, value in payload.items()
                if key not in ("report", "image_evidence")
            }
            payload["report_path"] = str(report_path)
            payload["truncated"] = True
        await asyncio.to_thread(self._store.save_conclusion, task_id, options_digest, payload)

    def _write_report_file(self, job_id: str, task_id: int, report: str) -> Path:
        reports_dir = self._output_root / job_id / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        path = reports_dir / f"{task_id}.md"
        path.write_text(report, encoding="utf-8")
        return path

    #: 名称摘要的键名回退顺序（按此顺序取第一个非空值）。
    _NAME_KEYS: ClassVar[tuple[str, ...]] = ("label", "name", "cause", "description")

    @classmethod
    def _first_named_field(cls, item: dict[str, Any]) -> str:
        """按 `_NAME_KEYS` 顺序取第一个非空值并 str()；都没有时返回空串。"""
        raw = next((item[key] for key in cls._NAME_KEYS if item.get(key)), "")
        return str(raw) if raw else ""

    @classmethod
    def _extract_name(cls, item: Any) -> str | None:
        """单个条目的名称；`None` 表示"该项不产出名称"（→ 丢弃）。

        ⚠️ 字符串条目**原样返回**，包括空串 —— 旧实现是
        `if isinstance(item, str): names.append(item)`，空串条目会被保留。
        这里要是把空串也过滤掉，就改变了对外行为（等价改造不许顺手改语义）。
        """
        if isinstance(item, str):
            return item
        if not isinstance(item, dict):
            return None
        name = cls._first_named_field(item)
        return name or None

    @classmethod
    def _summarize_names(cls, items: list[dict[str, Any]] | None) -> list[str]:
        """标签/根因名称摘要（dict 键名 label/name/cause/description 依次回退）。"""
        return [name for name in map(cls._extract_name, items or []) if name is not None]

    @staticmethod
    def _conclusion_summary_text(result: PipelineResult) -> str:
        """把单故障结论渲染成研发云可回写的摘要文本（失败/空结论返回空串）。"""
        try:
            rendered = render_conclusion(
                {
                    "root_causes": result.root_causes or [],
                    "improvements": result.improvements or [],
                    "conclusion_review": result.conclusion_review,
                }
            )
        except EmptyConclusionError:
            return ""
        except Exception as error:  # noqa: BLE001 摘要渲染失败不应中断 job 结果落库
            logger.debug("结论摘要渲染失败，跳过 summary 文本: {}", str(error)[:80])
            return ""
        return rendered.text

    @staticmethod
    def _summarize(result: PipelineResult) -> dict[str, object]:
        """单条结果摘要（S8 扩展 labels/root_causes 名称，汇入 summary.json）。"""
        return {
            "labels_count": len(result.labels or []),
            "root_causes_count": len(result.root_causes or []),
            "labels": JobRunner._summarize_names(result.labels),
            "root_causes": JobRunner._summarize_names(result.root_causes),
            "has_deep_root_causes": bool(result.deep_root_causes),
            "processing_time": result.processing_time,
        }

    # ---------- 终态导出（S8, design §6, AC-7.1/7.2）----------

    @staticmethod
    def _empty_conclusion_count(tasks: list[JobTask]) -> int:
        """结论为 "empty" 的单数（totals 里的 empty_conclusion）。"""
        return sum(
            1 for task in tasks if (task.result_summary or {}).get("conclusion_quality") == "empty"
        )

    @staticmethod
    def _task_payloads(entries: list[BatchReviewTaskEntry]) -> list[dict[str, Any]]:
        """task 条目 → summary.json 的载荷列表。

        summary.json 的契约键名为 `incident_passthrough`（models 层字段叫 `passthrough`），
        所以这里要把键改名 —— 这是对外契约，不要"顺手统一"成 passthrough。
        """
        payloads: list[dict[str, Any]] = []
        for entry in entries:
            payload = asdict(entry)
            payload["incident_passthrough"] = payload.pop("passthrough")
            payloads.append(payload)
        return payloads

    def _job_totals(self, job: Job, tasks: list[JobTask], job_id: str) -> dict[str, int]:
        """summary/报告里的总量统计。"""
        counts = self._store.get_task_counts(job_id)
        return {
            "total": job.total,
            "completed": counts.get(job_store.TASK_COMPLETED, 0),
            "failed": counts.get(job_store.TASK_FAILED, 0),
            "skipped": counts.get(job_store.TASK_SKIPPED, 0),
            "empty_conclusion": self._empty_conclusion_count(tasks),
        }

    def _export_job_outputs(self, job_id: str, *, terminal_status: str) -> None:
        """终态导出三件套：summary.json + batch_report.md/.html + batch_summary.xlsx。

        落盘 output/jobs/{job_id}/（m8 原子写）。任何导出异常向上抛，
        由 _finalize_job 捕获后让 job 停留 running，重启恢复自愈补导出。
        """
        job = self._store.get_job(job_id)
        if job is None:  # pragma: no cover - finalize 前置已确认存在
            raise ValueError(f"job not found: {job_id}")
        tasks = self._store.get_job_tasks(job_id)
        totals = self._job_totals(job, tasks, job_id)
        entries = [self._build_task_entry(job, task) for task in tasks]
        report = BatchReviewReport(
            job_id=job_id,
            batch_name=job.batch_name,
            status=terminal_status,
            totals=totals,
            elapsed_seconds=self._elapsed_seconds(job),
            detected_template=job.detected_template,
            tasks=entries,
        )

        job_dir = self._output_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        summary_payload: dict[str, Any] = {
            "job_id": job_id,
            "batch_name": job.batch_name,
            "status": terminal_status,
            "totals": totals,
            "elapsed_seconds": report.elapsed_seconds,
            "detected_template": job.detected_template,
            "tasks": self._task_payloads(entries),
        }
        _atomic_write_text(
            job_dir / "summary.json",
            json.dumps(summary_payload, ensure_ascii=False, indent=2),
        )
        _atomic_write_text(
            job_dir / "batch_report.md", render_batch_review_report(report, "markdown")
        )
        _atomic_write_text(
            job_dir / "batch_report.html", render_batch_review_report(report, "html")
        )
        export_batch_summary_xlsx(report, job_dir / "batch_summary.xlsx")

    @staticmethod
    def _as_str_list(value: Any) -> list[str]:
        """list → 逐项 str()；其它形态（含 None / dict / 标量）→ 空列表。"""
        if not isinstance(value, list):
            return []
        return [str(name) for name in value]

    @staticmethod
    def _as_dict(value: Any) -> dict[str, Any]:
        """dict 原样返回；其它形态 → 空 dict。"""
        if not isinstance(value, dict):
            return {}
        return value

    def _build_task_entry(self, job: Job, task: JobTask) -> BatchReviewTaskEntry:
        """task 级输出物条目：摘要来自 result_summary，透传列来自 incident_meta.extra。"""
        summary = task.result_summary or {}
        incident_meta = self._as_dict((job.incident_meta or {}).get(task.task_id))
        return BatchReviewTaskEntry(
            task_id=task.task_id,
            status=task.status,
            conclusion_source=task.conclusion_source,
            conclusion_quality=summary.get("conclusion_quality"),
            labels_summary=self._as_str_list(summary.get("labels")),
            root_causes_summary=self._as_str_list(summary.get("root_causes")),
            error=task.error,
            passthrough=self._as_dict(incident_meta.get("extra", {})),
        )

    @staticmethod
    def _elapsed_seconds(job: Job) -> float | None:
        """受理 → 当前时刻耗时（秒）；时间解析失败返回 None。"""
        try:
            started = datetime.fromisoformat(job.created_at)
            return (datetime.now(timezone.utc) - started).total_seconds()
        except (ValueError, TypeError):
            return None
