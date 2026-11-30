# 安装 fault-review（Windows，一键）

**这个目录解决一件事**：让同事**不用懂 Python** 也能用上 `fault-review` 命令。

## 用户只需要做两步

1. 双击 `install.cmd`
2. 重开一个终端，敲 `fault-review --help`

`install.cmd` 只是一个"找到 Python 3 → 把参数转给 `install.py`"的薄壳；真正的逻辑在
`install.py`（同样只用标准库，所以在 venv 建好之前也能跑）。

脚本会自己做完这些：

| 步骤 | 做了什么 |
|---|---|
| 找解释器 | 依次试 `py -3.13/3.12/3.11/3.10` 与 `python`，要求 ≥ 3.10 |
| 建 venv | `%LOCALAPPDATA%\fault-review\venv`（**不动系统 Python**，不抢别的项目依赖） |
| 装 wheel | 装脚本上一级 `dist\` 里最新的 `*.whl` 及其依赖 |
| 验证 | `fault-review --help` 必须退出 0 且含 `publish`，否则直接报错停下 |
| 写入口 | `%LOCALAPPDATA%\fault-review\bin\fault-review.cmd`（以及 `-check`） |
| 加 PATH | 只追加**当前用户** PATH 的 `...\bin`，原值备份到安装目录里 |

命令**不改变当前工作目录** —— `.env` 与 `output\` 都落在你敲命令的那个目录。

## 常用变体

```bat
rem 内网镜像（默认索引不可达时）
install.cmd --index-url http://<内网镜像>/simple

rem 离线机器：先在联网机器上 pip download 依赖，拷到同一目录
install.cmd --find-links \\share\wheels

rem 装到别的盘 / 不动 PATH（企业策略禁止改 PATH 时）
install.cmd --prefix D:\tools\fault-review --no-path

rem 指定某个 wheel / 重建 venv
install.cmd --wheel ..\dist\fault_review_analyzer-0.12.2-py3-none-any.whl
install.cmd --force
```

参数用 `--xxx` 双横线写法（`install.py` 是 argparse 解析的，不做 PowerShell 风格兼容）。

## 卸载

```bat
uninstall.cmd
```

只删两样：PATH 里由安装脚本追加的那一项，以及安装目录本身。PATH 原值同样留备份。
安全阀：目标目录最后一级必须叫 `fault-review`，否则拒绝执行——避免 `--prefix C:\` 这类
误操作把整个目录树带走。

## 排障

| 现象 | 原因 / 处理 |
|---|---|
| 装完当前窗口敲 `fault-review` 还是找不到 | 新终端才读得到 PATH；当前窗口执行 `set "PATH=%LOCALAPPDATA%\fault-review\bin;%PATH%"` |
| `没找到 Python 3.10+` | 装 Python 3.12（勾选 py launcher），重开终端再跑 |
| `pip install 失败` + 超时/DNS | 内网索引问题，加 `--index-url` 或 `--find-links` |
| `--help 里没有 publish` | 装到了旧 wheel：用 `--force` 重建 venv，或删 `dist\` 里的旧 whl 重新构建 |
| `PATH` 里有 `%USERPROFILE%` 之类的变量 | 安装器读的是注册表**原始值**并按原 value kind 写回，不会把变量展开成死路径 |
| 杀软拦截 | 脚本只是 venv + pip，非打包 exe；若仍被拦，让 IT 对 `%LOCALAPPDATA%\fault-review` 加白 |

## 这个 wheel 从哪来

仓库**没有**发布到 PyPI（实测 404），所以 `pip install fault-review-analyzer` 在外部机器上不成立。
wheel 由本仓构建：

```bash
python scripts/build_wheel.py            # 产物落 dist/，并当场校验规范库与命令入口
```

把 `dist\*.whl` 与本目录一起拷到共享盘，同事只需双击 `install.cmd`。

> 为什么不是单个 exe：那要额外的打包链与杀软对抗，体积也大得多。当前选择是
> "wheel + 自动建 venv"，把用户操作压到双击一次；exe 作为后续独立评估。
>
> 为什么安装器不是 `.ps1`：本仓没有 Pester 测试，而 xp-gate 的 Gate 5 对任何 staged
> `.ps1` 都要求 `coverage.xml`，缺文件即硬阻断提交（上游缺陷，见
> `.sprint-state/emergent-issues.md` A-17）。Python 是这套工具本来就有的前置依赖，
> 用 Python 写安装器既不新增依赖，也让安装逻辑进入现有的 pytest 覆盖面。
