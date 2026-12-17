from __future__ import annotations

import os
import time

ATTEMPTS = 20
DELAY_SECONDS = 0.05


def replace(src, dst, attempts: int = ATTEMPTS, delay: float = DELAY_SECONDS) -> None:
    # Windows 上目标文件被别的进程打开时 os.replace 抛 PermissionError，这里统一重试，其它模块只调 replace
    for index in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if index == attempts - 1:
                raise
            time.sleep(delay)
