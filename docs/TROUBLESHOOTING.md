# 故障排查指南

本指南提供了故障复盘分析工具常见问题的排查方法和解决方案。

## 目录

- [安装问题](#安装问题)
- [配置问题](#配置问题)
- [API 调用问题](#api-调用问题)
- [LLM 服务问题](#llm-服务问题)
- [嵌入生成问题](#嵌入生成问题)
- [聚类分析问题](#聚类分析问题)
- [性能问题](#性能问题)
- [内存问题](#内存问题)
- [数据存储问题](#数据存储问题)
- [日志问题](#日志问题)
- [测试问题](#测试问题)
- [API 服务问题](#api-服务问题)
- [容器化（Docker / Kubernetes）说明](#容器化docker--kubernetes说明)
- [获取帮助](#获取帮助)

## 安装问题

### 问题：Python 版本不兼容

**症状**：安装依赖时出现 Python 版本不兼容的错误。

**原因**：使用的 Python 版本低于要求的版本。

**解决方案**：
```bash
# 检查 Python 版本
python --version

# 确保使用 Python 3.10 或更高版本
# 如果版本过低，升级 Python 或使用虚拟环境
python3.10 -m venv .venv
source .venv/bin/activate
```

### 问题：依赖安装失败

**症状**：`pip install` 命令失败。

**原因**：网络问题或依赖包冲突。

**解决方案**：
```bash
# 升级 pip
pip install --upgrade pip

# 尝试使用国内镜像源
pip install -e ".[dev]" -i https://pypi.tuna.tsinghua.edu.cn/simple

# 如果遇到特定包的问题，尝试单独安装
pip install <package-name>

# 清理缓存后重试
pip cache purge
pip install -e ".[dev]"
```

### 问题：系统依赖缺失

**症状**：安装某些包时出现编译错误。

**原因**：缺少必要的系统依赖。

**解决方案**：

**对于 Ubuntu/Debian**：
```bash
sudo apt-get update
sudo apt-get install -y build-essential git libopenblas-dev liblapack-dev
```

**对于 macOS**：
```bash
xcode-select --install
brew install openblas lapack
```

**对于 Windows**：
- 安装 Visual C++ Build Tools
- 使用预编译的 wheel 包

## 配置问题

### 问题：环境变量未加载

**症状**：系统提示配置缺失，即使已经设置了 .env 文件。

**原因**：.env 文件未正确加载或格式错误。

**解决方案**：
```bash
# 检查 .env 文件是否存在
ls -la .env

# 检查 .env 文件格式
cat .env

# 确保 .env 文件格式正确，没有语法错误
# 例如：不要在值周围使用不必要的引号
```

**Python 代码中手动加载**：
```python
from dotenv import load_dotenv
import os

# 手动加载 .env 文件
load_dotenv()

# 验证变量是否加载
print(os.getenv("API_BASE_URL"))
```

### 问题：配置验证失败

**症状**：系统启动时提示配置验证失败。

**原因**：配置项缺失或格式错误。

**解决方案**：
```bash
# 查看 .env.example 文件了解必需的配置
cat .env.example

# 确保所有必需的配置项都已设置（无 LLM_PROVIDER：该配置项已删除，#28）
# API_BASE_URL
# DEVCLOUD_ACCESS_TOKEN
# LLM_MODEL
# LLM_API_KEY
# LLM_BASE_URL
# EMBEDDING_PROVIDER
# EMBEDDING_MODEL
# EMBEDDING_API_KEY
```

## API 调用问题

### 问题：API 认证失败

**症状**：调用 API 时出现 401 Unauthorized 错误。

**原因**：DEVCLOUD_ACCESS_TOKEN 无效或过期。

**解决方案**：
```bash
# 检查 DEVCLOUD_ACCESS_TOKEN 配置
echo $DEVCLOUD_ACCESS_TOKEN

# 确保 Token 有效且未过期
# 如果 Token 过期，重新获取并更新 .env 文件
```

**验证 API 连接**：
```python
import httpx
from src.api.client import APIClient
from src.config.manager import ConfigManager

config = ConfigManager().load(validate=False)

# 使用 httpx 直接测试 API
response = httpx.post(
    f"{config.api.base_url}/portal/ai-gateway/devspace/rpc/v3/work-item/900001/detail",
    headers={"Authorization": f"Bearer {config.api.api_key}"},
    json={}
)
print(response.status_code)
print(response.json())
```

### 问题：API 连接超时

**症状**：调用 API 时出现超时错误。

**原因**：网络问题或 API 服务响应慢。

**解决方案**：
```bash
# 检查网络连接
ping platform.example.com

# 检查 API 服务是否可用
# 使用浏览器或 curl 访问 API 文档
```

**增加超时时间**：
```python
# 在 .env 文件中增加 API_TIMEOUT
API_TIMEOUT=60
```

**使用重试机制**：
```python
# 在 .env 文件中增加 API_RETRY
API_RETRY=5
```

### 问题：API 接口 404

**症状**：调用 API 时出现 404 Not Found 错误。

**原因**：API 路径错误或接口不存在。

**解决方案**：
```bash
# 检查 API_BASE_URL 配置
echo $API_BASE_URL

# 检查 API 文档确认接口路径
# 查看 swagger.txt 文件
```

**检查 API 路径前缀**：
```python
from src.api.client import APIClient
from src.config.manager import ConfigManager

config = ConfigManager().load(validate=False)

# 查看 API 路径配置
print(config.api)

# 尝试直接访问 API 文档
print(f"{config.api.base_url}/portal/ai-gateway/devspace/apidocs")
```

## LLM 服务问题

### 问题：LLM API 认证失败

**症状**：调用 LLM 服务时出现 401 Unauthorized 错误。

**原因**：LLM_API_KEY 无效或过期。

**解决方案**：
```bash
# 检查 LLM 配置
echo $LLM_API_KEY
echo $LLM_BASE_URL

# 确保 API Key 有效
# 如果 Key 过期，重新获取并更新 .env 文件
```

**验证 LLM 连接**：
```python
import httpx
from src.config.manager import ConfigManager

config = ConfigManager().load(validate=False)

# 测试 LLM API 连接（无 LLM_PROVIDER：端点完全由 LLM_BASE_URL / llm.base_url 决定，#28）
cfg = config.load(validate=False)
headers = {"Authorization": f"Bearer {cfg.llm.api_key}"}
url = f"{cfg.llm.base_url.rstrip('/')}/models"

response = httpx.get(url, headers=headers)
print(response.status_code)
print(response.json())
```

### 问题：LLM 服务超时

**症状**：调用 LLM 服务时出现超时错误。

**原因**：网络问题或 LLM 服务响应慢。

**解决方案**：
```bash
# 检查网络连接
# 尝试访问 LLM 服务的文档或状态页
```

**调整 LLM 参数**：
```bash
# 减少 LLM_MAX_TOKENS
LLM_MAX_TOKENS=1024

# 调整 LLM_TEMPERATURE
LLM_TEMPERATURE=0.5
```

### 问题：LLM 模型不存在

**症状**：调用 LLM 服务时提示模型不存在。

**原因**：LLM_MODEL 配置错误。

**解决方案**：
```bash
# 检查 LLM_MODEL 配置
echo $LLM_MODEL

# 查看 LLM 提供商的文档确认可用的模型
# OpenAI: gpt-4, gpt-3.5-turbo, etc.
# Qwen: qwen-turbo, qwen-plus, etc.
# Volcengine: doubao-seed-1-8-251228, etc.
```

## 嵌入生成问题

### 问题：嵌入生成失败

**症状**：生成嵌入时出现错误。

**原因**：嵌入服务配置错误或服务不可用。

**解决方案**：
```bash
# 检查嵌入配置
echo $EMBEDDING_PROVIDER
echo $EMBEDDING_MODEL
echo $EMBEDDING_API_KEY
echo $EMBEDDING_BASE_URL

# 确保嵌入服务配置正确
```

**验证嵌入服务连接**：
```python
import httpx
from src.config.manager import ConfigManager

config = ConfigManager().load(validate=False)

# 测试嵌入 API 连接（provider 白名单：openai/bge/m3e/codebert/zhipu/local/volcengine/custom/sentence-transformers；
# 端点由 embedding.base_url / EMBEDDING_BASE_URL 决定——`custom` = 任意 OpenAI 兼容网关）
cfg = config.load(validate=False)
headers = {"Authorization": f"Bearer {cfg.embedding.api_key}"}
url = f"{cfg.embedding.base_url.rstrip('/')}/models"

response = httpx.get(url, headers=headers)
print(response.status_code)
```

### 问题：嵌入生成速度慢

**症状**：生成嵌入需要很长时间。

**原因**：批处理大小不合适或网络问题。

**解决方案**：
```bash
# 调整嵌入批处理大小
EMBEDDING_BATCH_SIZE=20

# 使用本地嵌入模型
EMBEDDING_PROVIDER=local
EMBEDDING_MODEL=all-MiniLM-L6-v2
```

## 聚类分析问题

### 问题：聚类结果为空

**症状**：聚类分析没有生成任何聚类。

**原因**：最小聚类大小设置过大或数据不足。

**解决方案**：
```bash
# 调整最小聚类大小
CLUSTERING_MIN_CLUSTER_SIZE=3

# 调整最小样本数
CLUSTERING_MIN_SAMPLES=2

# 确保有足够的数据进行聚类
# 建议至少有 10 个以上的任务
```

### 问题：聚类效果不好

**症状**：聚类结果不符合预期，任务分配不准确。

**原因**：嵌入质量不好或聚类算法参数不合适。

**解决方案**：
```bash
# 尝试不同的嵌入模型
EMBEDDING_MODEL=all-MiniLM-L6-v2
# 或
EMBEDDING_MODEL=text-embedding-3-large

# 调整聚类参数
CLUSTERING_METRIC=cosine  # 或 euclidean
CLUSTERING_MIN_CLUSTER_SIZE=5
CLUSTERING_MIN_SAMPLES=3

# 尝试不同的聚类算法
# （如果支持）
CLUSTERING_ALGORITHM=kmeans
```

## 性能问题

### 问题：分析速度慢

**症状**：分析任务需要很长时间。

**原因**：数据量大或处理逻辑复杂。

**解决方案**：
```bash
# 启用缓存
CACHE_ENABLED=true
CACHE_TTL=86400

# 禁用不必要的功能
# 例如：不使用 LLM 进行分析
# 或在命令行中指定
fault-analyzer analyze single 12345 --no-llm
```

**代码优化**：
```python
# 使用异步处理
# 使用批处理
# 使用并行计算
```

### 问题：启动速度慢

**症状**：系统启动需要很长时间。

**原因**：模型加载或初始化慢。

**解决方案**：
```bash
# 使用本地模型缓存
# 预加载模型
```

**使用轻量级模型**：
```bash
# 使用轻量级的嵌入模型
EMBEDDING_MODEL=all-MiniLM-L6-v2

# 使用轻量级的 LLM 模型
LLM_MODEL=gpt-3.5-turbo
```

## 内存问题

### 问题：内存不足

**症状**：系统出现 OutOfMemoryError 或被系统杀死。

**原因**：数据量大或内存使用不当。

**解决方案**：
```bash
# 减少批处理大小
EMBEDDING_BATCH_SIZE=10

# 使用流式处理
# 避免一次性加载所有数据
```

**增加系统内存**：为进程留足内存（本项目无容器编排配套，容器部署时按通用方式调资源限额）。

**使用内存优化**：
```python
# 及时释放不再使用的对象
# 使用生成器而不是列表
# 使用更高效的数据结构
```

## 数据存储问题

### 问题：SQLite 数据库错误

**症状**：SQLite 数据库操作失败。

**原因**：数据库文件损坏或权限问题。

**解决方案**：
```bash
# 缓存库默认在 ./data/cache/cache.db（CACHE_DB_PATH 可覆盖）
# 备份数据库文件
cp data/cache/cache.db data/cache/cache.db.backup

# 尝试修复数据库
sqlite3 data/cache/cache.db .recover > data/cache/cache.db.fixed
mv data/cache/cache.db.fixed data/cache/cache.db

# 如果无法修复，删除损坏的数据库（缓存可重新拉取）
rm data/cache/cache.db
# 系统会自动创建新的数据库
```

### 问题：文件系统权限错误

**症状**：无法写入输出文件或日志文件。

**原因**：目录权限不正确。

**解决方案**：
```bash
# 确保输出目录存在
mkdir -p output
mkdir -p logs

# 检查目录权限
ls -la output
ls -la logs

# 修改目录权限
chmod 755 output
chmod 755 logs

# 如果需要，修改所有者
chown -R user:user output
chown -R user:user logs
```

## 日志问题

### 问题：日志文件未生成

**症状**：logs 目录中没有日志文件。

**原因**：日志配置不正确。

**解决方案**：
```bash
# 检查日志配置
echo $LOG_LEVEL
echo $LOG_FILE

# 确保日志目录存在
mkdir -p logs

# 检查目录权限
ls -la logs
```

### 问题：日志级别不生效

**症状**：日志输出不符合设置的 LOG_LEVEL。

**原因**：装配发生在**进程入口**，取值的优先级是 `env` > `config/config.yaml` > 字段默认值。
所以两种情况会看起来"不生效"：

1. 你在 `config/config.yaml` 里写了 `logging.level`，但环境里存在同名 `LOG_LEVEL`（env 赢）；
2. 你绕过入口直接 import 库用（`python -c "from src... import ..."`、自己写的脚本），
   那没有任何人调用 `setup_logging()`，loguru 用的是它的默认 sink（stderr，级别 INFO）。

**解决方案**：

```python
# 需要的形态/级别一律经唯一装配入口设置，不要自己 logger.remove()/add()
# ——那等于给全仓造第二个装配点，级别与格式会在两处互相覆盖
from src.utils.logger import setup_logging

setup_logging(level="DEBUG", log_format="console", log_file="./logs/app.log")
```

排查顺序：`echo $LOG_LEVEL` → `config/config.yaml` 的 `logging` 段 → 确认走的是
`fault-analyzer` / `python -m src.api.server` 入口。日志文件为空时先看 `LOG_FILE` 是否被
注释掉（不设就只写 stderr）；`logs/` 目录不存在不用管，文件 sink 会自建父目录。

## 测试问题

### 问题：测试失败

**症状**：运行 pytest 时测试失败。

**原因**：配置问题或依赖缺失。

**解决方案**：
```bash
# 确保测试环境配置正确
cp .env.example .env.test
# 编辑 .env.test 文件

# 运行特定测试文件
pytest tests/test_clustering.py -v

# 运行特定测试
pytest tests/test_clustering.py::test_cluster_analysis -v

# 查看详细的测试输出
pytest tests/ -v --tb=long
```

### 问题：测试覆盖率低

**症状**：测试覆盖率未达到 `pyproject.toml` 中 `[tool.coverage.report] fail_under` 设定的阈值（当前 82%）。

**原因**：缺少测试或测试未覆盖某些代码路径。

**解决方案**：
```bash
# 查看覆盖率报告
pytest tests/ -v --cov=src --cov-report=html
# 打开 htmlcov/index.html 查看详细报告

# 为未覆盖的代码添加测试
```

## API 服务问题

### 问题：API 服务无法启动

**症状**：启动 API 服务时失败。

**原因**：端口被占用或配置错误。

**解决方案**：
```bash
# 检查端口是否被占用
lsof -i :8000  # Linux/macOS
# 或
netstat -ano | findstr :8000  # Windows

# 使用不同的端口
API_PORT=8001

# 检查配置是否正确
echo $API_HOST
echo $API_PORT
echo $API_VALID_TOKENS
```

### 问题：API 服务响应 500 错误

**症状**：访问 API 接口时出现 500 Internal Server Error。

**原因**：服务内部错误。

**解决方案**：
```bash
# 查看服务日志（取决于你的部署方式：直接运行看终端/日志文件 LOG_FILE，systemd 用 journalctl）
journalctl -u fault-review -f  # 如果使用 systemd

# 启用调试日志
LOG_LEVEL=DEBUG
```

### 问题：API 服务速率限制

**症状**：访问 API 接口时出现 429 Too Many Requests 错误。

**原因**：请求频率超过限制。

**解决方案**：
```bash
# 增加速率限制
API_RATE_LIMIT=120

# 或在客户端实现请求重试和退避机制
```

## 容器化（Docker / Kubernetes）说明

**本项目不提供 Dockerfile 或 Kubernetes 清单**（`docs/DEPLOYMENT.md` 明言：它是一组
Python CLI 命令 + 一个 FastAPI 服务，不依赖容器编排）。若你的部署环境必须容器化，
按通用 Python 应用方式封装即可（基础镜像 + `pip install` 包 + 入口命令），
本仓不维护虚构的现成配置。

## 获取帮助

如果以上解决方案无法解决你的问题，请尝试以下方式获取帮助：

1. **查看项目文档**：查看 docs 目录下的其他文档
2. **搜索 Issues**：在 GitHub 上搜索类似的 Issue
3. **提交 Issue**：在 GitHub 上提交新的 Issue，包含：
   - 问题的详细描述
   - 复现步骤
   - 错误日志
   - 系统环境信息（操作系统、Python 版本、依赖版本等）
   - 截图（如果有帮助）

---

**最后更新**: 2026-12-17（对齐交接批次：去已删 LLM_PROVIDER/ChromaDB/Docker 章节、修配置字段与 CLI 示例）
