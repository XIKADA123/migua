"""单轮唤醒入口。

保持 `uv run python run_once.py` 可用，实现都在 miluan/pipeline/run_once.py。
"""

from __future__ import annotations

from miluan.pipeline.run_once import main

if __name__ == "__main__":
    raise SystemExit(main())
