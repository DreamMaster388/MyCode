"""沙箱读写根的单元测试。"""
import os
import sys

from agents.sandbox import (
    SYSTEM_READ_ROOTS,
    SandboxRoots,
    read_roots_for,
    write_roots_for,
)


# ---------------- SYSTEM_READ_ROOTS ----------------

def test_system_read_roots_are_nonempty_absolute_paths():
    assert SYSTEM_READ_ROOTS
    assert all(os.path.isabs(root) for root in SYSTEM_READ_ROOTS)


def test_system_read_roots_include_interpreter_prefix():
    prefixes = {
        os.path.realpath(p) for p in (sys.prefix, getattr(sys, "base_prefix", "")) if p
    }
    assert {os.path.realpath(root) for root in SYSTEM_READ_ROOTS} & prefixes


def test_system_read_roots_are_converged():
    """系统读根按用途收敛, 不再整目录放开 /etc、/proc、/sys。"""
    assert "/etc" not in SYSTEM_READ_ROOTS
    assert "/proc" not in SYSTEM_READ_ROOTS
    assert "/sys" not in SYSTEM_READ_ROOTS
    assert "/etc/ssl" in SYSTEM_READ_ROOTS
    assert "/etc/passwd" in SYSTEM_READ_ROOTS


# ---------------- read_roots_for ----------------

def test_read_roots_includes_system_and_extra(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()

    roots = read_roots_for(SandboxRoots(read_roots=(str(ws),)))

    assert os.path.realpath(str(ws)) in roots
    existing_system = {
        os.path.realpath(root)
        for root in SYSTEM_READ_ROOTS
        if os.path.exists(os.path.realpath(root))
    }
    assert existing_system <= set(roots)
    assert all(isinstance(root, str) for root in roots)
    assert len(roots) == len(set(roots))


def test_read_roots_skips_missing_dirs(tmp_path):
    missing = tmp_path / "missing"

    roots = read_roots_for(SandboxRoots(read_roots=(str(missing),)))

    assert os.path.realpath(str(missing)) not in roots


def test_read_roots_includes_existing_files(tmp_path):
    """读根可以是文件(如 /etc/passwd), 启动器会只授予 read_file。"""
    secret = tmp_path / "approved.txt"
    secret.write_text("x", encoding="utf-8")

    roots = read_roots_for(SandboxRoots(read_roots=(str(secret),)))

    assert os.path.realpath(str(secret)) in roots


def test_read_roots_dedups_alias(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()

    roots = read_roots_for(SandboxRoots(read_roots=(str(ws), str(ws) + "/.")))

    assert roots.count(os.path.realpath(str(ws))) == 1


def test_read_roots_read_all_returns_root():
    assert read_roots_for(SandboxRoots(read_all=True)) == ["/"]


# ---------------- write_roots_for ----------------

def test_write_roots_empty_is_read_only(tmp_path):
    assert write_roots_for(SandboxRoots(read_roots=(str(tmp_path),))) == []


def test_write_roots_include_approved_roots_and_tmp(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()

    roots = write_roots_for(SandboxRoots(write_roots=(str(ws),)))

    assert os.path.realpath(str(ws)) in roots
    assert os.path.realpath("/tmp") in roots


def test_write_roots_skip_missing_dirs(tmp_path):
    missing = tmp_path / "missing"

    roots = write_roots_for(SandboxRoots(write_roots=(str(missing),)))

    assert os.path.realpath(str(missing)) not in roots
