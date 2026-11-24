"""主角姓名生成：玩家自定义优先，未自定义时现场取一个自然中文名。

为什么新增这个文件：此前 6 处运行时代码写死"林舟"，导致每局主角都叫林舟。
现在把取名收敛到一处、按本局种子确定性生成，保证同一局内各处读到同一个名字，
不同局则不同。玩家显式给名字时（intent.protagonist_hint["name"]）原样使用。
"""

from __future__ import annotations

import hashlib

# 中性偏中性的常见中文姓名，避免连续几局撞名；不用生僻字，方便阅读与 TTS。
_NAMES: tuple[str, ...] = (
    "林舟", "苏晚", "陈默", "江屿", "沈知", "顾言", "许清", "陆行", "温书", "宋临",
    "叶深", "周叙", "唐予", "何砚", "梁栖", "孟川", "谢临", "韩枝", "罗铮", "吴桐",
    "郑遥", "孙澈", "方觉", "白桦", "程野", "江迟", "林越", "许墨", "顾盼", "沈舟",
    "苏禾", "陈屿", "周明", "叶宁", "陆沉", "温言", "宋辞", "唐舟", "何川", "梁月",
)


def pick_protagonist_name(*, hint: dict[str, str] | None = None, seed: str = "") -> str:
    """玩家给了名字就用它，否则按 seed 确定性取一个，同 seed 恒定、不同 seed 分散。"""
    custom = (hint or {}).get("name", "")
    if custom and custom.strip():
        return custom.strip()[:16]
    digest = hashlib.sha256((seed or "rensheng-default").encode("utf-8")).digest()
    return _NAMES[int.from_bytes(digest[:8], "big") % len(_NAMES)]
