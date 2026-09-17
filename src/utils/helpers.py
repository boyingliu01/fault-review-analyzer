import re
from datetime import datetime
from typing import Any


def truncate_text(text: str, max_length: int = 1000) -> str:
    if len(text) <= max_length:
        return text
    return text[:max_length] + "..."


def sanitize_text(text: str) -> str:
    result = []
    for char in text:
        if ord(char) < 32:
            if char in "\n\r\t":
                result.append(char)
        else:
            result.append(char)
    return "".join(result)


def format_datetime(dt: datetime | None, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    if dt is None:
        return ""
    return dt.strftime(fmt)


def extract_code_blocks(text: str) -> list[str]:
    pattern = r"```[\w]*\n(.*?)```"
    matches = re.findall(pattern, text, re.DOTALL)
    return [match.strip() for match in matches]


def extract_stack_traces(text: str) -> list[str]:
    patterns = [
        r"(?:Exception|Error|Traceback)[\s\S]*?(?=\n\n|\Z)",
        r"at\s+[\w.]+\([^)]*\)",
        r"[\w.]+Exception:\s*[^\n]+",
    ]

    traces = []
    for pattern in patterns:
        matches = re.findall(pattern, text)
        traces.extend(matches)

    return traces


def extract_sql_queries(text: str) -> list[str]:
    keywords = ["SELECT", "INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP"]
    pattern = r"\b(" + "|".join(keywords) + r")\b[\s\S]*?(?=;|$)"

    matches = re.findall(pattern, text, re.IGNORECASE)
    return [match.strip() for match in matches if match.strip()]


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def count_tokens_estimate(text: str) -> int:
    return len(text.split())


def chunk_text(text: str, chunk_size: int = 1000, overlap: int = 100) -> list[str]:
    if len(text) <= chunk_size:
        return [text]

    chunks = []
    start = 0

    while start < len(text):
        end = start + chunk_size
        chunk = text[start:end]

        if end < len(text) and overlap > 0:
            last_space = chunk.rfind(" ")
            if last_space != -1 and last_space > chunk_size - overlap:
                end = start + last_space
                chunk = text[start:end]

        chunks.append(chunk.strip())
        start = end - overlap if end < len(text) else end

    return [c for c in chunks if c]


def normalize_evidence(evidence: Any) -> list[str]:
    """把"证据"归一化为行列表（兼容 list / str / None）。

    放在这里而不是某个域内：`RootCause.evidence` 的注解是 `list[str]`，但 LLM 常按
    prompt 里"证据列表"的字面理解输出一整段字符串——`dataclass` 不做运行时校验，字符串
    就一路传到渲染层，Jinja 的 `{% for ev in cause.evidence %}` 于是**逐字符**成条
    （#14 的快照基线正是这么错的）。消费者有两个域（Delphi 复审组装材料、报告渲染载荷），
    两边各写一份归一化就会分叉，因此唯一实现放工具层。

    多行字符串按行拆开；空白条目丢弃——它们既不是证据，也不该在报告里留下空 bullet。
    """
    if evidence is None:
        return []
    if isinstance(evidence, list):
        return [str(item) for item in evidence if str(item).strip()]
    text = str(evidence).strip()
    return [line for line in text.splitlines() if line.strip()] if text else []
