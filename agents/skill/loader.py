"""Skills 加载器

启动时扫描 `skills/` 下的元数据，按需读取 `SKILL.md` 正文；支持重新扫描。
"""

from pathlib import Path
from typing import Dict, Optional
import re
import yaml
from dataclasses import dataclass


@dataclass
class Skill:
    """技能数据类：元数据、正文与所在目录。"""

    name: str
    description: str
    body: str
    path: Path
    dir: Path


class SkillLoader:
    """技能加载器。

    使用示例：
    loader = SkillLoader(skills_dir=Path(".agents/skills"))
    skill = loader.get_skill("grill")
    print(skill.body)
    """

    def __init__(self, skills_dir: Path):
        """初始化技能加载器并扫描元数据。"""
        self.skills_dir = Path(skills_dir)

        # 完整技能缓存
        self.skills_cache: Dict[str, Skill] = {}

        # 仅元数据缓存（启动时加载）
        self.metadata_cache: Dict[str, Dict] = {}

        self._scan_skills()

    def _scan_skills(self):
        """扫描 skills/ 目录，加载元数据；目录缺失或不可读时视为没有技能。"""
        try:
            entries = sorted(self.skills_dir.iterdir(), key=lambda item: item.name)
        except OSError:
            return

        for skill_dir in entries:
            try:
                if not skill_dir.is_dir():
                    continue

                skill_md = skill_dir / "SKILL.md"
                if not skill_md.exists():
                    continue

                # 只读取 frontmatter（元数据）
                metadata = self._parse_frontmatter_only(skill_md)
            except OSError:
                continue
            if not metadata:
                continue

            name = metadata.get("name")
            description = metadata.get("description")
            if not isinstance(name, str) or not name.strip():
                continue
            if not isinstance(description, str) or not description.strip():
                continue
            if name in self.metadata_cache:
                # 同名技能按目录名排序取第一个，其余忽略。
                continue

            self.metadata_cache[name] = {
                "name": name,
                "description": description,
                "path": skill_md,
                "dir": skill_dir,
            }

    def _parse_frontmatter_only(self, path: Path) -> Optional[Dict]:
        """仅解析 YAML frontmatter；解析失败返回 None。"""
        try:
            content = path.read_text(encoding="utf-8")
        except Exception:
            return None

        # 匹配 --- 分隔符之间的内容
        match = re.match(r'^---\s*\n(.*?)\n---\s*\n', content, re.DOTALL)

        if not match:
            return None

        yaml_str = match.group(1)

        try:
            metadata = yaml.safe_load(yaml_str)
        except yaml.YAMLError:
            return None

        if not isinstance(metadata, dict):
            return None

        # 验证必须字段
        if "name" not in metadata or "description" not in metadata:
            return None

        return metadata

    def get_skill(self, name: str) -> Optional[Skill]:
        """按需加载完整技能；不存在或读取失败时返回 None。"""
        # 检查缓存
        if name in self.skills_cache:
            return self.skills_cache[name]

        # 检查元数据
        if name not in self.metadata_cache:
            return None

        metadata = self.metadata_cache[name]

        # 读取完整内容
        try:
            content = metadata["path"].read_text(encoding="utf-8")
        except Exception:
            return None

        # 提取 frontmatter 和 body
        match = re.match(r'^---\s*\n(.*?)\n---\s*\n?(.*)$', content, re.DOTALL)

        if not match:
            return None

        frontmatter, body = match.groups()

        # 解析 frontmatter（验证一致性）
        try:
            parsed_metadata = yaml.safe_load(frontmatter)
        except yaml.YAMLError:
            return None

        if not isinstance(parsed_metadata, dict):
            return None

        skill = Skill(
            name=parsed_metadata.get("name", name),
            description=parsed_metadata.get("description", ""),
            body=body.strip(),
            path=metadata["path"],
            dir=metadata["dir"],
        )

        if not skill.body:
            return None

        # 缓存
        self.skills_cache[name] = skill

        return skill

    def reload(self):
        """重新扫描技能目录；新增、修改、删除在下次读取时生效。"""
        self.skills_cache.clear()
        self.metadata_cache.clear()
        self._scan_skills()
