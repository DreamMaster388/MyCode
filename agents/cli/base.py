from abc import ABC, abstractmethod

class Command(ABC):
    def __init__(self, name: str, description: str):
        self.name = name
        self.description = description

    @abstractmethod
    def execute_command(self, text, guard=None) -> str:
        """执行命令并把可展示的输出返回给调用方。"""
