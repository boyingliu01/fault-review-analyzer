# 示例规范库（公开仓）

本目录只有 **一份合成的示例规范库**，用于公开仓的开发与测试。

## 为什么是合成的

真实规范库是**公司资产**：它在公开的行业通用规范基础上加入了公司特有的工程约定，
不能随公开仓分发。因此：

| 内容 | 位置 | 是否进公开仓 |
|---|---|---|
| 示例规则（本目录，8 条虚构规则） | `data/standards/example/` | ✅ 是 |
| 真实规范库（25 个家族 / 两千余条规则） | `data/standards/production/` | ❌ 否（`.gitignore`） |
| 规范原文（59 篇 markdown） | `data/standards/online-source/` | ❌ 否（`.gitignore`） |

## 本目录能覆盖什么

示例规则**内容全部虚构**，但**结构、字段、层级取值与真实库完全一致**：

| 字段 | 示例值 | 说明 |
|---|---|---|
| `id` / `code` | `DEMO-0001` | 真实库形如 `JAVA-0001` |
| `code_seq` | `D000000` | 真实库形如 `J000000` |
| `level` | `强制` / `建议` | 与真实库同一套取值 |
| `category` / `subcategory` | `示例编码规范` / `集合处理` | 分类层级同构 |
| `examples` | `[]` | 可为空列表 |
| `source_doc_id` / `source_book_id` | `0` | 示例不指向任何真实文档 |

因此**装载、解析、召回、匹配的代码路径都能被完整测试**——被测的是"能不能正确处理这类结构"，
而不是"某条真实规则的具体结论对不对"。

## 需要真实库时

1. 从内部仓库获取 `data/standards/production/` 与 `data/standards/online-source/`
2. 放回仓库对应位置（已被 `.gitignore`，不会误提交）
3. 跑 `pytest tests/knowledge/` —— 依赖真实数据的用例会自动从 `skip` 转为执行

若只想临时指定目录：

```bash
STANDARDS_DATA_DIR=/path/to/production pytest tests/
```

## 测试是怎么区分两种环境的

`tests/knowledge/conftest.py` 用 `HAS_REAL_STANDARDS` 判断真实库是否存在：

- **存在** → 内容类断言真跑
- **不存在** → `pytest.skip("需要真实规范库（公司资产，不随公开仓分发）")`

⚠️ **跳过不是绿灯**：公开仓的 CI 里这些用例显示为 `skipped`，不是 `passed`。
看到 `skipped` 就知道"这部分没验证过"，而不是"验证通过了"。
