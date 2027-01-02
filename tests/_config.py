"""测试用最小 config.yaml 模板（单点维护，避免各测试各抄一份）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def write_test_config(
    path: Path,
    db_path: Path | str,
    *,
    timeout: int = 30,
    retry: int = 3,
    api_key: str = "test-token",
    output_dir: Path | str | None = None,
) -> Path:
    """写一份带临时缓存库的最小 config.yaml。"""
    cache_db = str(db_path).replace("\\", "/")
    text = f"""api:
  base_url: "https://example.com"
  timeout: {timeout}
  retry: {retry}
  api_key: "{api_key}"
llm:
  provider: "openai"
  model: "gpt-4"
  api_key: ""
embedding:
  provider: "openai"
  model: "text-embedding-3-small"
  api_key: ""
clustering:
  algorithm: "hdbscan"
  min_cluster_size: 3
  min_samples: 2
  metric: "cosine"
cache:
  db_path: "{cache_db}"
  ttl: 3600
  enabled: true
"""
    if output_dir is not None:
        output = str(output_dir).replace("\\", "/")
        text += f'output:\n  directory: "{output}"\n'
    path.write_text(text, encoding="utf-8")
    return path
