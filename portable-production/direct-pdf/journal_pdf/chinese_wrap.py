"""Use the operating system ICU word boundaries for CJK labels."""
from __future__ import annotations
import ctypes
import functools
import re
import sys
from ctypes.util import find_library
from collections.abc import Callable

from .common import FigureError


_SINGLE_HAN = re.compile(r'[\u3400-\u9fff]')

_BREAK_FUNCTIONS = ('ubrk_open', 'ubrk_first', 'ubrk_next', 'ubrk_close')


@functools.lru_cache(maxsize=1)
def _linux_break_functions():
    # Older ICU releases provide the break iterator in icui18n.
    for library in ('icuuc', 'icui18n'):
        soname = find_library(library)
        if not soname:
            continue
        try:
            lib = ctypes.CDLL(soname)
        except OSError:
            continue
        version = re.search(r'\.so\.(\d+)(?:\.|$)', soname)
        suffixes = (f'_{version[1]}', '') if version else ('',)
        for suffix in suffixes:
            try:
                return tuple(getattr(lib, name + suffix) for name in _BREAK_FUNCTIONS)
            except AttributeError:
                continue
    raise OSError('ICU break iterator is unavailable')


@functools.lru_cache(maxsize=1024)
def _words(text):
    try:
        if sys.platform.startswith('linux'):
            open_break, first_break, next_break, close_break = _linux_break_functions()
        else:
            lib = ctypes.CDLL('icu.dll')
            open_break, first_break, next_break, close_break = (
                getattr(lib, name) for name in _BREAK_FUNCTIONS
            )
        open_break.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint16),
                               ctypes.c_int32, ctypes.POINTER(ctypes.c_int32)]
        open_break.restype = ctypes.c_void_p
        for boundary in (first_break, next_break):
            boundary.argtypes = [ctypes.c_void_p]
            boundary.restype = ctypes.c_int32
        close_break.argtypes = [ctypes.c_void_p]
        raw=text.encode('utf-16-le');chars=(ctypes.c_uint16*(len(raw)//2)).from_buffer_copy(raw);err=ctypes.c_int32(0)
        iterator=open_break(1,b'zh_CN',chars,len(chars),ctypes.byref(err))
        if not iterator or err.value>0:raise FigureError('chinese_segmentation_unavailable','系统中文分词不可用')
        try:
            start=first_break(iterator);parts=[]
            while (end:=next_break(iterator))!=-1:
                parts.append(raw[start*2:end*2].decode('utf-16-le'));start=end
        finally:close_break(iterator)
        if ''.join(parts)!=text:raise FigureError('chinese_segmentation_invalid','中文分词未保留原文')
        return tuple(parts)
    except OSError as error:
        raise FigureError('chinese_segmentation_unavailable','系统中文分词不可用，请提供明确换行') from error


def _pieces(text: str, max_chars: float) -> list[str]:
    pieces=[]
    for chunk in re.findall(r'[\u3400-\u9fff]+|[A-Za-z0-9]+(?:[._:/-][A-Za-z0-9]+)*|[^\u3400-\u9fffA-Za-z0-9]',text):
        if re.fullmatch(r'[\u3400-\u9fff]+',chunk):
            # ICU may split publication terms such as “预处理” across adjacent words.
            # Cut around the entire known term before applying its usual boundaries.
            words=[]
            for segment in re.split(r'(预处理|卡尔曼|滤波|优化|规整)',chunk):
                if not segment:
                    continue
                if segment in {'预处理', '卡尔曼', '滤波', '优化', '规整'}:
                    words.append(segment)
                    continue
                suffix=next((v for v in ('电路','芯片','模块') if segment.endswith(v) and len(segment)>len(v)),None)
                words.extend(list(_words(segment[:-len(suffix)]))+[suffix] if suffix else _words(segment))
        else:words=[chunk]
        for word in words:
            # Keep the suffix boundary if absorbing it would leave the first Han
            # character alone before the second one.
            leading_pair = len(pieces) == 2 and all(_SINGLE_HAN.fullmatch(p) for p in pieces)
            if word in {'电路','芯片','模块'} and pieces and not leading_pair and len(pieces[-1]+word)<=max_chars:
                pieces[-1]+=word
            else:pieces.append(word)
    return pieces


def _keep_first_line_together(pieces, width, measure):
    """Join an initial single Han character to the next complete token."""
    first = next((i for i, piece in enumerate(pieces) if not piece.isspace()), len(pieces))
    if first == len(pieces) or not _SINGLE_HAN.fullmatch(pieces[first]):
        return pieces
    for end in range(first + 1, len(pieces)):
        if pieces[end].isspace():
            continue
        token = ''.join(pieces[:end + 1])
        token_width = measure(token)
        if token_width > width:
            raise FigureError('label_word_too_wide', f'首行不能只留一个汉字，且「{token}」超过限宽',
                              token=token, width_pt=width, token_width_pt=token_width)
        return [token, *pieces[end + 1:]]
    return pieces


def wrap_chinese(text, max_chars):
    """Break at word boundaries without changing source text."""
    pieces = _keep_first_line_together(_pieces(text, max_chars), max_chars, len)
    lines=[];line=''
    for piece in pieces:
        if line and len(line)+len(piece)>max_chars:lines.append(line);line=''
        line+=piece
    if line:lines.append(line)
    return '\n'.join(lines)


def wrap_measured(text: str, width_pt: float, measure: Callable[[str], float]) -> str:
    """Use existing ICU word boundaries and actual ink widths; never split a token."""
    lines: list[str] = []
    for paragraph in text.split('\n'):
        line = ''
        pieces = _pieces(paragraph, float('inf'))
        if not lines:
            pieces = _keep_first_line_together(pieces, width_pt + 1e-6, measure)
        for token in pieces:
            if token.isspace():
                line += token
                continue
            if measure(token) > width_pt + 1e-6:
                raise FigureError('label_word_too_wide', '完整词组超过限宽，请调整布局',
                                  token=token, width_pt=width_pt, token_width_pt=measure(token))
            if line and measure(line + token) > width_pt + 1e-6:
                lines.append(line)
                line = ''
            line += token
        lines.append(line)
    return '\n'.join(lines)
