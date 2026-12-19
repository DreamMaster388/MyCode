"""测试目录的共享 pytest 入口：把 test/ 放进 sys.path，便于各测试导入 helpers。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
