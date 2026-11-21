# -*- coding: utf-8 -*-
"""落盘工具：把工作簿稳妥地写成 xlsx。

单独成一个模块，是为了让 `render`（三份主表）和 `bulletin`（邮件版）
共用同一套落盘逻辑，又不至于互相 import 成环。
"""

from __future__ import annotations

import os
import time
from pathlib import Path


def save_xlsx(wb, path, retries: int = 4, delay: float = 0.5) -> bool:
    """稳妥落盘：先写同目录临时文件，再原子替换；被短暂占用时自动重试。

    直接 save() 覆盖目标文件有两个毛病：
      1. 目标被任何程序（Excel/WPS/预览面板/杀软扫描）以独占方式打开就整条失败；
      2. 写到一半崩了会留下半截坏文件。
    先写临时文件再 os.replace，目标本身不会被写坏；占用若只是瞬时的，
    重试几次就过去了，不必手动关软件。
    """
    path = Path(path)
    tmp = path.with_name(f".{path.stem}.saving.xlsx")
    try:
        wb.save(tmp)
    except PermissionError:
        return False

    for i in range(retries + 1):
        try:
            os.replace(tmp, path)
            return True
        except PermissionError:
            if i == retries:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                return False
            time.sleep(delay)
    return False
