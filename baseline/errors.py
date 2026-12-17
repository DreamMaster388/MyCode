"""基线运行错误。"""


class BaselineError(RuntimeError):
    """基线入口或子进程无法完成场景。"""


__all__ = ["BaselineError"]

