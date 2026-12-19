"""Chief of Staff demo service: combines chat, tasks, A2A connectivity and state."""
from __future__ import annotations

from .chief_a2a import ChiefA2AMixin
from .chief_base import ChiefBase, ChiefEventHub, build_chief_adapters
from .chief_chat import ChiefChatMixin
from .chief_exec import ChiefExecMixin
from .chief_tasks import ChiefTaskMixin


class ChiefService(ChiefExecMixin, ChiefTaskMixin, ChiefA2AMixin, ChiefChatMixin, ChiefBase):
    """Single owner of persona trials, tasks, approvals, A2A jobs and egress audit."""

    def __init__(self, config: dict, store, memory, db_path=None, hub: ChiefEventHub | None = None):
        super().__init__(config, store, memory, db_path=db_path, hub=hub)
        self._job_inputs: dict[str, str] = {}
        self._job_input_events: dict[str, object] = {}


__all__ = [
    "ChiefService",
    "ChiefEventHub",
    "build_chief_adapters",
    "CAPABILITIES",
]
