from __future__ import annotations

import logging

from miluan.core import stats_rules

# events.jsonl 是唯一事实，state.json 随时可以推翻重算
def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
    events = stats_rules.read_events()
    state = stats_rules.rebuild()
    print(f"事件 {len(events)} 条，round={state.get('round')}")
    print(f"状态层：{state['status']}")
    print(f"个性层：{state['personality']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
