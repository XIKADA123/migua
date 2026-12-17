# 表里没登记的步骤一律当不可打断：最坏多等一步，不会写坏文件
UNINTERRUPTIBLE_STEPS = frozenset(
    {
        "batch_submit",
        "batch_fetch",
        "events_append",
        "wiki_write",
        "queue_write",
        # 整步含上传、建 job、落请求文件，停在中间会留下孤儿 job，还必须整页落 wiki
        "filter",
        "compile",
    }
)

INTERRUPTIBLE_STEPS = frozenset(
    {
        "forage",
        "work",
        "meta_decide",
        "report_build",
        "read_diet",
    }
)


def can_interrupt(step_name: str) -> bool:
    if step_name in UNINTERRUPTIBLE_STEPS:
        return False
    return step_name in INTERRUPTIBLE_STEPS
