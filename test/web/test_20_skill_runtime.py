"""20 技能命令的运行时行为：热更新、容错与同名规则。"""
import os
import shutil

import pytest

from test_19_skills import (
    AgentBuilder,
    command_text,
    make_client,
    submit,
    write_skill,
)


@pytest.fixture
def builder():
    return AgentBuilder()


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    return base


def skill_file(skill_dir, name, description, body):
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n",
        encoding="utf-8",
    )


def test_modified_body_takes_effect_on_next_command(root, builder):
    skill_dir = write_skill(root, "grill", "grill", "访谈", "# 旧正文")
    client, session = make_client(root, builder)

    submit(client, session, "/grill")
    assert builder.last.runs == [
        f'<skill name="grill" dir="{skill_dir}"># 旧正文</skill>'
    ]

    skill_file(skill_dir, "grill", "访谈", "# 新正文")

    submit(client, session, "/grill")
    assert builder.last.runs[-1] == (
        f'<skill name="grill" dir="{skill_dir}"># 新正文</skill>'
    )


def test_new_skill_is_visible_without_restart(root, builder):
    client, session = make_client(root, builder)

    submit(client, session, "/later 先发")
    assert builder.last.runs == []
    assert "未知命令" in command_text(session.event_snapshot()[0])

    skill_dir = write_skill(root, "later", "later", "后加", "# 后加")

    submit(client, session, "/later 再发")
    assert builder.last.runs == [
        f'<skill name="later" dir="{skill_dir}"># 后加</skill>\n\n再发'
    ]


def test_deleted_skill_becomes_unknown_command(root, builder):
    skill_dir = write_skill(root, "grill", "grill", "访谈", "# 访谈")
    client, session = make_client(root, builder)

    submit(client, session, "/grill")
    assert len(builder.last.runs) == 1

    shutil.rmtree(skill_dir)

    submit(client, session, "/grill")
    assert len(builder.last.runs) == 1
    assert "未知命令" in command_text(session.event_snapshot()[0])


def test_bad_skill_files_are_skipped_and_service_stays_usable(root, builder):
    write_skill(root, "good", "good", "好", "# 可用的")
    bad_missing = root / ".agents" / "skills" / "badmissing"
    bad_missing.mkdir(parents=True)
    skill_file(bad_missing, "badmissing", "", "# 缺描述")
    bad_yaml = root / ".agents" / "skills" / "badyaml"
    bad_yaml.mkdir(parents=True)
    (bad_yaml / "SKILL.md").write_text(
        "---\nname: [\ndescription: 坏\n---\n\n# 坏 YAML\n",
        encoding="utf-8",
    )
    bad_empty = root / ".agents" / "skills" / "badempty"
    bad_empty.mkdir(parents=True)
    (bad_empty / "SKILL.md").write_text(
        "---\nname: badempty\ndescription: 空正文\n---\n\n",
        encoding="utf-8",
    )

    client, session = make_client(root, builder)

    submit(client, session, "/good 请求")
    assert len(builder.last.runs) == 1

    for name in ("badmissing", "badyaml", "badempty"):
        submit(client, session, f"/{name}")
        assert len(builder.last.runs) == 1, name
        assert "未知命令" in command_text(session.event_snapshot()[0])

    events = session.event_snapshot()[0]
    assert not [event for event in events if event["type"] == "error"]

    submit(client, session, "/good 再来")
    assert len(builder.last.runs) == 2


def test_duplicate_name_uses_sorted_first_directory(root, builder):
    first = write_skill(root, "a-skill", "dup", "重复", "# A 正文")
    write_skill(root, "b-skill", "dup", "重复", "# B 正文")

    client, session = make_client(root, builder)

    submit(client, session, "/dup")
    assert builder.last.runs == [
        f'<skill name="dup" dir="{first}"># A 正文</skill>'
    ]

    submit(client, session, "/dup")
    assert builder.last.runs[-1] == (
        f'<skill name="dup" dir="{first}"># A 正文</skill>'
    )


def test_missing_skills_directory_is_treated_as_empty(root, builder):
    assert not (root / ".agents" / "skills").exists()
    client, session = make_client(root, builder)

    submit(client, session, "/anything 请求")

    assert builder.last.runs == []
    assert "未知命令" in command_text(session.event_snapshot()[0])
    assert not [event for event in session.event_snapshot()[0]
                if event["type"] == "error"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root 不受目录权限限制")
def test_unreadable_skills_directory_recovers(root, builder):
    skills_dir = root / ".agents" / "skills"
    skill_dir = write_skill(root, "grill", "grill", "访谈", "# 访谈")
    client, session = make_client(root, builder)

    os.chmod(skills_dir, 0o000)
    try:
        submit(client, session, "/grill")
        assert builder.last.runs == []
        assert "未知命令" in command_text(session.event_snapshot()[0])
    finally:
        os.chmod(skills_dir, 0o700)

    submit(client, session, "/grill")
    assert builder.last.runs == [
        f'<skill name="grill" dir="{skill_dir}"># 访谈</skill>'
    ]
