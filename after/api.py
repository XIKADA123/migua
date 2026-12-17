"""接口入口。

保持 `uv run python api.py` 可用，实现都在 miluan/server/api.py。
"""

from __future__ import annotations

from miluan.server.api import main

if __name__ == "__main__":
    raise SystemExit(main())
