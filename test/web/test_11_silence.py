"""进程级静默：启动横幅之后 stdout/stderr 都被丢弃。"""
import io
import sys

from agents.web.silence import NullStream, output_is_silenced, silence_process_output


def test_silence_discards_writes_and_does_not_restore():
    terminal = io.StringIO()
    original_out, original_err = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = terminal
    try:
        silence_process_output()

        assert output_is_silenced()
        print("运行期噪声")
        sys.stderr.write("运行期错误\n")
        assert terminal.getvalue() == ""
    finally:
        sys.stdout, sys.stderr = original_out, original_err


def test_null_stream_accepts_writes_without_side_effects():
    stream = NullStream()
    assert stream.write("abc") == 3
    assert stream.flush() is None
    assert stream.isatty() is False
    assert stream.writable() is True
