"""文件文本的编解码与保真能力。

读、写、编辑三个工具共用同一套规则, 避免各自实现导致口径不一:

- 严格 UTF-8: 非法字节直接报错, 不用替换字符兜底, 不猜测其它编码。
- BOM 保真: 读时把 UTF-8 BOM 当可剥离前缀(模型看不到 U+FEFF), 写回时按需恢复。
- 换行风格: 探测文件既有的行尾序列, 供编辑把替换串对齐到该风格。
"""
from __future__ import annotations

import re
from typing import List, Tuple

BOM = "\ufeff"
_UTF8_BOM_BYTES = b"\xef\xbb\xbf"
_LINE_BREAK = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")


class NotUtf8Text(Exception):
    """文件内容不是合法的 UTF-8 文本。"""


def decode_text(raw: bytes) -> Tuple[bool, str]:
    """把字节解码成文本, 返回 (是否带 BOM, 不含 BOM 的文本)。

    非法 UTF-8 抛 NotUtf8Text, 调用方据此拒绝处理该文件。
    """
    has_bom = raw.startswith(_UTF8_BOM_BYTES)
    if has_bom:
        raw = raw[len(_UTF8_BOM_BYTES):]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise NotUtf8Text(str(exc)) from exc
    # 字节流没有前缀 BOM, 但文本里仍可能残留 U+FEFF(例如双重编码), 一并剥离。
    if not has_bom and text.startswith(BOM):
        return True, text[len(BOM):]
    return has_bom, text


def encode_text(text: str, has_bom: bool) -> bytes:
    """把文本编码回字节, 按 has_bom 决定是否写回 BOM。"""
    body = text.lstrip(BOM) if has_bom else text
    data = body.encode("utf-8")
    return _UTF8_BOM_BYTES + data if has_bom else data


def detect_newline(text: str) -> str:
    """探测文本使用的换行风格; 找不到 \r\n 时按 \n 处理。"""
    return "\r\n" if "\r\n" in text else "\n"


def split_lines(text: str) -> List[str]:
    """按 \r\n、\r、\n 切行并保留原行尾。

    与 str.splitlines 不同, 不把 \f、\v、\x1c-\x1e、\x85、U+2028 等
    其它字符当行尾, 保证行号与旧实现一致。
    """
    return _LINE_BREAK.findall(text)


def apply_newline(text: str, newline: str) -> str:
    """把文本里的 \n 对齐到 newline 风格; newline 为 \n 时原样返回。"""
    if newline == "\n":
        return text
    return text.replace("\r\n", "\n").replace("\n", newline)
