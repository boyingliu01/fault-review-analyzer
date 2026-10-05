"""原子 JSON 落盘助手（rank 2：修复破损的持久化通道）。

背景：批量脚本此前对 progress_*.json 用裸 ``open("w") + json.dump``，既无
临时文件 + 原子替换，也无写前备份。一次进程中断/磁盘满会留下半截 JSON，
下次续跑时损坏文件被静默当作「未完成」重新入队并被无备份覆盖——已付费的
LLM 复审结果（尤其 conclusion_review 无法从 PipelineResult 重建）永久丢失。

``atomic_write_json`` 把「临时文件 + os.replace 原子替换 + 可选写前备份」
收敛为单一助手，供所有破坏性落盘路径统一调用。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

__all__ = ["atomic_write_json"]


def atomic_write_json(
    path: Path | str,
    obj: Any,
    *,
    backup_dir: Path | str | None = None,
    indent: int | None = 2,
) -> Path:
    """原子写 JSON：临时文件 + ``os.replace`` 原子替换，可选写前备份。

    - 先写同目录临时文件 ``<name>.tmp``，再 ``Path.replace``（底层 os.replace，
      同目录内原子）覆盖目标。中断只会残留 ``.tmp``，目标文件要么是旧完整
      内容、要么是新完整内容，绝不出现半截 JSON。
    - ``backup_dir`` 非空且目标已存在时，替换前先 ``shutil.copyfile`` 到备份
      目录（保留原文件名）——破坏性覆盖前留有可恢复副本。

    Args:
        path: 目标文件路径（父目录不存在时自动创建）。
        obj: 可 JSON 序列化对象（``ensure_ascii=False`` 保留中文）。
        backup_dir: 备份目录；None 表示不备份。
        indent: JSON 缩进（默认 2，与既有 progress 文件格式一致）；``None`` = 紧凑单行，
            给"体积由数字数组决定"的机器缓存用（embeddings 用 indent=2 会把文件放大数倍）。

    Returns:
        目标文件 ``Path``。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if backup_dir is not None and target.exists():
        bdir = Path(backup_dir)
        bdir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(target, bdir / target.name)
    tmp = target.parent / f"{target.name}.tmp"
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8")
    tmp.replace(target)
    return target
