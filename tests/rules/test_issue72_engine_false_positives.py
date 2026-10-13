"""#72 回归锁：engine.py 内建规则 java-001/003/004 的裸正则误报修复。

现象（12049314 实测）：Delphi 复审 4 条违规 100% 撤销——java-001 命中 getter 链、
java-003 命中已关闭资源、java-004 命中单线程局部集合、J000025 把线程安全集合
反向误判。本文件锁 engine 侧三条规则的修复行为：

- java-001：负向排除 getter/fluent 链（exclude_pattern）
- java-003：负向排除 try-with-resources / 显式 close() 的资源
- java-004：正向前提要求多线程上下文（context_pattern）+ 子串排除
  ConcurrentHashMap/CopyOnWrite*
"""

from src.rules.engine import RulesEngine


def _java_rules(code: str) -> set[str]:
    """运行引擎，返回命中的 java-001/003/004 规则 id 集合。"""
    engine = RulesEngine()
    violations = engine.check(
        {"development": {"commits": [{"message": "", "diff": code}]}}
    )
    return {v.rule_id for v in violations if v.rule_id in ("java-001", "java-003", "java-004")}


class TestJava001ChainNullCheck:
    def test_getter_chain_not_flagged(self):
        """#72：obj.getConfig().getValue() 是约定判空安全的 getter 链，不报。"""
        assert "java-001" not in _java_rules(
            'String s = obj.getConfig().getValue();'
        )

    def test_genuine_chain_still_flagged(self):
        """非 getter 形态的链式调用仍应命中（保留对潜在 NPE 的召回）。"""
        assert "java-001" in _java_rules("return a.b().c();")


class TestJava003ResourceClose:
    def test_bare_resource_without_close_flagged(self):
        """无关闭形态的资源创建仍报 java-003。"""
        assert "java-003" in _java_rules(
            'InputStream in = new FileInputStream(file);'
        )

    def test_try_with_resources_not_flagged(self):
        """已用 try-with-resources 管理，不报 java-003。"""
        assert "java-003" not in _java_rules(
            'try (InputStream in = new FileInputStream(file)) { read(in); }'
        )

    def test_explicit_close_not_flagged(self):
        """有显式 .close()，不报 java-003。"""
        assert "java-003" not in _java_rules(
            'InputStream in = new FileInputStream(file);\nin.close();'
        )


class TestJava004Concurrency:
    def test_concurrent_collection_still_flagged(self):
        """真实并发场景（newFixedThreadPool + new HashMap<>）仍命中。"""
        assert "java-004" in _java_rules(
            "ExecutorService pool = Executors.newFixedThreadPool(4);\n"
            "Map<String, Object> m = new HashMap<>();"
        )

    def test_single_thread_local_collection_not_flagged(self):
        """单线程方法内局部集合不再误报 java-004。"""
        assert "java-004" not in _java_rules(
            "List<String> l = new ArrayList<>();"
        )

    def test_thread_safe_collection_not_flagged(self):
        """new ConcurrentHashMap<>() 不被子串误判为 java-004。"""
        assert "java-004" not in _java_rules(
            "Map<String, Object> m = new ConcurrentHashMap<>();"
        )

    def test_thread_safe_collection_in_concurrent_context_not_flagged(self):
        """即使有并发上下文，线程安全集合也不报（排除优先级最高）。"""
        assert "java-004" not in _java_rules(
            "ExecutorService pool = Executors.newFixedThreadPool(4);\n"
            "Map<String, Object> m = new ConcurrentHashMap<>();"
        )

    def test_distant_concurrency_signal_does_not_flag_local_collection(self):
        """#72：并发信号与集合**相距很远（跨方法，>窗口 60 行）**时，局部集合不报。

        旧实现 context_pattern 对整段代码全局 re.search——只要文件里任一处有
        并发关键词，全文件的 new HashMap<>() 都被判 java-004（12049314 实测
        71%~83% 的集合在并发窗口之外仍被误报）。作用域限定后：信号不在命中
        行 ±60 行窗口内即不触发。
        """
        code = (
            "public void singleThreadMethod() {\n"
            "    List<String> l = new ArrayList<>();\n"      # 单线程局部集合
            "    Map<String, Object> m = new HashMap<>();\n"
            "}\n"
            + ("\n".join(f"    // filler {i} doNothing();" for i in range(80))) + "\n"
            + "public void parallelMethod() {\n"
            "    ExecutorService pool = Executors.newFixedThreadPool(4);\n"  # 远距离并发信号
            "}\n"
        )
        assert "java-004" not in _java_rules(code)

    def test_close_concurrency_signal_flags_shared_collection(self):
        """#72：并发信号与集合**同一窗口内**（同方法共享）时仍命中。"""
        code = (
            "ExecutorService pool = Executors.newFixedThreadPool(4);\n"
            "Map<String, Object> shared = new HashMap<>();\n"
            "for (Callable<Object> t : tasks) { }\n"
        )
        assert "java-004" in _java_rules(code)
