"""正文纯净度守卫：过滤大模型思考标签（<think>）与创作方案/章纲外泄，防止策划文直接进入游戏对白窗。"""

from __future__ import annotations

import re

_THINK_BLOCK_RE = re.compile(r"<think\b[^>]*>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_THINK_OPEN_TAG = "<think>"
_THINK_CLOSE_TAG = "</think>"

_MD_HEADING_LINE_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*$")
_OUTLINE_STRONG_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,6}\s*)?"
    r"(?:言情|悬疑|现实|治愈|虐心|恐怖|玄幻|逆袭)?(?:小说)?(?:创作方案|写作方案|写作大纲|章纲|创作思路|分章方案|故事规划)"
    r"|(?:^|\n)\s*#{1,6}\s*[一二三四五六七八九十\d]+[、.．]\s*(?:章节定位|情感基调|开场事件|情节推进|人物与语言|明确弃用|本章结束|核心冲突|伏笔)"
    r"|(?:^|\n)\s*(?:###?\s*)?(?:一|二|三|四|五|六)[、.．]\s*(?:章节定位与情感基调|开场事件设计|本章情节推进|人物与语言要点|明确弃用的素材|本章结束时读者应获得的信号)"
    r"|本章结束时读者应获得的信号|明确弃用的素材|核心现实理由[:：]|写前决策[:：]"
)
_OUTLINE_SECTION_RE = re.compile(
    r"^\s*(?:#{1,6}\s+|\*\*)(?:第[一二三四五六七八九十\d]+段[:：]|"
    r"[一二三四五六七八九十\d]+[、.．]\s*(?:定位|基调|事件|情节|人物|素材|伏笔|信号|冲突)|"
    r"伏笔[一二三四\d]+[（(]|互怼尺度[:：]|这个理由的好处是[:：])",
    flags=re.MULTILINE,
)
_MD_BULLET_BOLD_RE = re.compile(r"^\s*[-*]\s+\*\*[^*\n]{2,24}\*\*[：:]", flags=re.MULTILINE)


def strip_think_tags(text: str) -> str:
    """移除模型输出中夹带的 <think>...</think> 或孤立残余思考标签。"""
    cleaned = _THINK_BLOCK_RE.sub("", text or "")
    lowered = cleaned.lower()
    if _THINK_CLOSE_TAG in lowered and _THINK_OPEN_TAG not in lowered:
        idx = lowered.find(_THINK_CLOSE_TAG)
        cleaned = cleaned[idx + len(_THINK_CLOSE_TAG):]
    elif _THINK_OPEN_TAG in cleaned.lower():
        idx = cleaned.lower().find(_THINK_OPEN_TAG)
        cleaned = cleaned[:idx]
    return cleaned.strip()


def strip_leading_markdown_heading(text: str) -> str:
    """若正文首行仅多出了一行 Markdown 章节标题（如 '# 第一章 忙'），剥离标题保留正文。"""
    raw = (text or "").replace("\r\n", "\n").lstrip()
    lines = raw.split("\n")
    if lines and _MD_HEADING_LINE_RE.match(lines[0]):
        rest = "\n".join(lines[1:]).lstrip("\n")
        if rest:
            return rest
    return (text or "").strip()


def looks_like_planning_outline(text: str) -> bool:
    """判断输出是否为创作方案/章纲/分析文档，而非可以直接给玩家阅读的小说正文。"""
    sample = strip_think_tags(text)
    if not sample:
        return False
    if _OUTLINE_STRONG_RE.search(sample):
        return True
    md_headings = [line for line in sample.splitlines() if _MD_HEADING_LINE_RE.match(line)]
    if len(md_headings) >= 2:
        return True
    section_hits = len(_OUTLINE_SECTION_RE.findall(sample))
    bullet_hits = len(_MD_BULLET_BOLD_RE.findall(sample))
    if section_hits >= 2:
        return True
    if (md_headings or section_hits >= 1) and bullet_hits >= 2:
        return True
    if bullet_hits >= 4:
        return True
    return False


def sanitize_story_prose(text: str) -> str:
    """清洗模型正文中的思考标签与误带的首行 Markdown 标题。"""
    cleaned = strip_think_tags(text)
    if not looks_like_planning_outline(cleaned):
        cleaned = strip_leading_markdown_heading(cleaned)
    return cleaned.strip()


def clean_markdown_title(text: str) -> str:
    """清理标题误带的 Markdown '#' 前缀与加粗星号。"""
    cleaned = strip_think_tags(text)
    cleaned = re.sub(r"^\s*#{1,6}\s*", "", cleaned)
    cleaned = cleaned.replace("**", "").strip()
    return cleaned


class ThinkTagStreamFilter:
    """流式增量过滤器：跨分片剥离 <think>...</think>，不让思考标签半截漏出。"""

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buf += chunk
        out: list[str] = []
        while self._buf:
            low = self._buf.lower()
            if self._in_think:
                end_idx = low.find(_THINK_CLOSE_TAG)
                if end_idx >= 0:
                    self._buf = self._buf[end_idx + len(_THINK_CLOSE_TAG):]
                    self._in_think = False
                    if not out:
                        self._buf = self._buf.lstrip("\r\n")
                    continue
                keep = len(_THINK_CLOSE_TAG) - 1
                if len(self._buf) > keep:
                    self._buf = self._buf[-keep:]
                break
            start_idx = low.find(_THINK_OPEN_TAG)
            if start_idx >= 0:
                if start_idx > 0:
                    out.append(self._buf[:start_idx])
                self._buf = self._buf[start_idx + len(_THINK_OPEN_TAG):]
                self._in_think = True
                continue
            hold = 0
            max_check = min(len(low), len(_THINK_OPEN_TAG) - 1)
            for k in range(max_check, 0, -1):
                if _THINK_OPEN_TAG.startswith(low[-k:]):
                    hold = k
                    break
            if hold:
                if len(self._buf) > hold:
                    out.append(self._buf[:-hold])
                    self._buf = self._buf[-hold:]
                break
            out.append(self._buf)
            self._buf = ""
        return "".join(out)

    def flush(self) -> str:
        if self._in_think:
            self._buf = ""
            return ""
        rem = self._buf
        self._buf = ""
        return rem
