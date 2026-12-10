"""配置管理"""

from pydantic import BaseModel, model_validator


class Config(BaseModel):
    """Agent 配置：上下文治理与可观测性。"""

    # 上下文工程配置
    context_window: int = 128000  # 上下文窗口大小（tokens）
    compression_threshold: float = 0.8  # 压缩阈值（0.8 = 80%时触发压缩）
    context_truncation_enabled: bool = False  # 是否启用上下文裁剪
    context_truncation_threshold: int = 2000  # 触发裁剪的字符数下界
    context_truncation_head_chars: int = 1500  # 保留开头字符数
    context_truncation_tail_chars: int = 500  # 保留结尾字符数
    context_summary_enabled: bool = False  # 是否启用摘要
    context_summary_keep_rounds: int = 10  # 摘要时完整保留最近多少轮
    context_recall_enabled: bool = False  # 是否启用历史召回

    @model_validator(mode="after")
    def _fallback_invalid_truncation_config(self) -> "Config":
        """裁剪参数非法时整组回退默认值，不中断 Config 创建。"""
        if (
            self.context_truncation_threshold <= 0
            or self.context_truncation_head_chars < 0
            or self.context_truncation_tail_chars < 0
            or self.context_truncation_head_chars + self.context_truncation_tail_chars
            > self.context_truncation_threshold
        ):
            self.context_truncation_threshold = 2000
            self.context_truncation_head_chars = 1500
            self.context_truncation_tail_chars = 500
        return self

    @model_validator(mode="after")
    def _fallback_invalid_summary_config(self) -> "Config":
        """摘要保留轮数非法时回退默认值，不中断 Config 创建。"""
        if self.context_summary_keep_rounds < 1:
            self.context_summary_keep_rounds = 10
        return self

    # 可观测性配置
    trace_enabled: bool = True  # 是否启用 Trace 记录
    trace_dir: str = "memory/traces"  # Trace 文件保存目录
    trace_sanitize: bool = True  # 是否脱敏敏感信息
    trace_html_include_raw_response: bool = False  # HTML 是否包含原始响应
