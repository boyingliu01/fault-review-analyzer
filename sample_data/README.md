# sample_data/ — fresh-clone 脱敏小样本 fixture

本目录是**合成**的小样本数据集，供接收方在**没有生产故障数据**时冒烟验证批量脚本
链路是否跑通。由 [`scripts/gen_sample_fixtures.py`](../scripts/gen_sample_fixtures.py)
生成，可安全入库。

> ⚠️ **数据全为虚构**：假 urId（900001+）、通用故障标题/描述/代码 diff，**不含任何
> 真实生产故障、客户名或任务号**。真实数据请按下方「获取真实数据」自行 fetch，严禁入库。

## 目录内容

```
sample_data/
├── all_urids.json              # run_all_parallel 的输入清单样本 {"urids": [...]}
├── cache.db                    # 任务缓存样本（schema 同生产：cache 表 + idx_expires_at）
├── output/
│   ├── progress_900001.json    # 存量结论样本（900001/900002 为构造的重复单对）
│   ├── progress_900002.json
│   └── progress_900003.json
└── README.md                   # 本文件
```

## 离线冒烟（无需 API key）

`align_duplicate_conclusions.py` 是纯本地重复单识别（不调 LLM），最适合冒烟：

```bash
python scripts/align_duplicate_conclusions.py \
    --out-dir sample_data/output --cache-db sample_data/cache.db --dry-run
```

预期输出（识别出构造的重复单对，退出码 0）：

```
复用 1 对（dry-run）: [(900001, 900002)]
跳过 0 对: []
borderline 0 对（见清单）
```

其余批量脚本（`rerun_conclusions.py` / `run_delphi_review.py` / `run_all_parallel.py`）
会调用 LLM，需先配置 `.env` 的 API key，才能对样本跑通；未配置时它们会**明确报错并
返回非零退出码**（而非静默假成功）。

## 重新生成 / 自定义

fixture 可随时重建（幂等，覆盖旧文件）：

```bash
python scripts/gen_sample_fixtures.py                 # 生成到 sample_data/
python scripts/gen_sample_fixtures.py --out <dir>     # 指定输出根目录
```

## 获取真实数据

样本仅用于验证脚本链路，**不能**复现任何真实报告数字。要分析真实故障单：

1. 复制 `.env.example` → `.env`，填入 API base_url 与 key（详见根目录 README）。
2. 用 fetch 流程拉取故障数据入 `data/cache/cache.db`（见根 README『首次运行前置步骤』）。
3. 将待分析 urId 写入 `data/all_urids.json`（格式参考本目录 `all_urids.json`）。
4. 运行 `python scripts/run_all_parallel.py all` 生成 `output/progress_*.json`。
