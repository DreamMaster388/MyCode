"""SandboxProvider 的后端选择与任意 argv 包装测试。"""

import os

import pytest

from agents.sandbox import (
    BwrapBackend,
    LandlockBackend,
    SandboxProvider,
    SandboxRoots,
    SandboxUnavailableError,
)


def _roots(tmp_path):
    return SandboxRoots(
        read_roots=(str(tmp_path),),
        write_roots=(str(tmp_path),),
    )


def test_no_backend_is_fail_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(BwrapBackend, "available", lambda self: False)
    monkeypatch.setattr(LandlockBackend, "available", lambda self: False)

    with pytest.raises(SandboxUnavailableError):
        SandboxProvider().wrap(["rg", "--version"], _roots(tmp_path))


def test_prefers_landlock_when_both_available(monkeypatch, tmp_path):
    monkeypatch.setattr(BwrapBackend, "available", lambda self: True)
    monkeypatch.setattr(LandlockBackend, "available", lambda self: True)

    confined = SandboxProvider().wrap(["rg", "--version"], _roots(tmp_path))

    assert confined.backend == "landlock"
    assert "--mode" in confined.argv
    assert "workspace-write" in confined.argv
    assert confined.argv[-2:] == ("rg", "--version")


def test_falls_back_to_bwrap_without_read_roots(monkeypatch, tmp_path):
    """landlock 不可用时降级 bwrap: 能包装 argv, 但没有读限制。"""
    monkeypatch.setattr(BwrapBackend, "available", lambda self: True)
    monkeypatch.setattr(LandlockBackend, "available", lambda self: False)

    confined = SandboxProvider().wrap(["rg", "--version"], _roots(tmp_path))

    assert confined.backend == "bwrap"
    assert confined.argv[0] == "bwrap"
    assert confined.argv[-2:] == ("rg", "--version")
    assert "--read-root" not in confined.argv


def test_landlock_wrap_passes_read_and_write_roots(monkeypatch, tmp_path):
    monkeypatch.setattr(BwrapBackend, "available", lambda self: False)
    monkeypatch.setattr(LandlockBackend, "available", lambda self: True)

    argv = SandboxProvider().wrap(["rg", "--version"], _roots(tmp_path)).argv
    read_values = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--read-root"]
    write_values = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--write-root"]

    assert os.path.realpath(str(tmp_path)) in read_values
    assert os.path.realpath("/usr") in read_values
    assert os.path.realpath(str(tmp_path)) in write_values
    assert argv[-2:] == ("rg", "--version")


def test_landlock_read_only_passes_no_write_roots(monkeypatch, tmp_path):
    monkeypatch.setattr(BwrapBackend, "available", lambda self: False)
    monkeypatch.setattr(LandlockBackend, "available", lambda self: True)
    roots = SandboxRoots(read_roots=(str(tmp_path),))

    argv = SandboxProvider().wrap(["rg", "--version"], roots).argv
    read_values = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--read-root"]

    assert "--write-root" not in argv
    assert os.path.realpath(str(tmp_path)) in read_values


def test_wrap_rejects_empty_argv(tmp_path):
    with pytest.raises(ValueError):
        SandboxProvider().wrap([], _roots(tmp_path))


def test_forced_bwrap_only(monkeypatch, tmp_path):
    monkeypatch.setattr(BwrapBackend, "available", lambda self: False)
    monkeypatch.setattr(LandlockBackend, "available", lambda self: True)

    with pytest.raises(SandboxUnavailableError):
        SandboxProvider(backend="bwrap").wrap(["rg", "--version"], _roots(tmp_path))
