"""E-2：讨论侧事件 → 观测记录的桥接。

讨论事件本体留在黑板 run["events"] 里；本桥接只在 controller 已有的 on_event 钩子上
追加一条"观测视角"记录，payload 引用事件序号而不复制事件全文（同一事实一条记录）。
不改 controller.py 本体。
"""

from __future__ import annotations

from typing import Any, Callable

# 讨论事件类型 → (subject_type, obs_type)。未列出的类型不写观测（避免噪声）。
_DISCUSSION_EVENT_MAP: dict[str, tuple[str, str]] = {
    "RUN_STARTED": ("run", "state_change"),
    "DISCUSSION_STARTED": ("run", "state_change"),
    "STAGE_ENTERED": ("stage", "state_change"),
    "STAGE_COMPLETED": ("stage", "state_change"),
    "CLAIM_ADDED": ("agent", "output"),
    "OBJECTION_RAISED": ("agent", "output"),
    "PROPOSAL_DRAFTED": ("agent", "output"),
    "EVALUATION_SUMMARY": ("agent", "output"),
    "CONSENSUS_REACHED": ("run", "state_change"),
    "REQUIREMENTS_CONFIRMED": ("run", "state_change"),
    "R1_PUBLISHED": ("run", "output"),
    "DISCUSSION_COMPLETED": ("run", "state_change"),
    "DISCUSSION_STOPPED": ("run", "error"),
    "WAITING_HUMAN": ("run", "state_change"),
}


def make_discussion_observer(store: Any) -> Callable[[dict[str, Any], dict[str, Any]], None]:
    """构造一个可挂到 DiscussionController.on_event 的观察函数。"""

    def observe(run: dict[str, Any], event: dict[str, Any]) -> None:
        event_type = event.get("type") or ""
        mapping = _DISCUSSION_EVENT_MAP.get(event_type)
        if mapping is None:
            return
        subject_type, obs_type = mapping
        after = event.get("after") or {}
        try:
            store.record(
                {
                    "run_id": run.get("run_id") or "",
                    "subject_type": subject_type,
                    "subject_id": str(after.get("stage") or run.get("run_id") or "run"),
                    "obs_type": obs_type,
                    "occurred_at": event.get("time"),
                    "stage": after.get("stage"),
                    "context": {},
                    "payload": {
                        "event_seq": event.get("sequence"),
                        "event_type": event_type,
                    },
                }
            )
        except Exception:
            # 观测是派生视图，不阻断讨论主流程。
            pass

    return observe
