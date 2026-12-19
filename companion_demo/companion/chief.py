"""Chief of Staff demo service: combines chat, tasks, A2A, duplex realtime and state."""
from __future__ import annotations

from .chief_a2a import ChiefA2AMixin
from .chief_base import CAPABILITIES, ChiefBase, ChiefEventHub, build_chief_adapters
from .chief_chat import ChiefChatMixin
from .chief_duplex_core import ChiefDuplexCoreMixin
from .chief_duplex_input import ChiefDuplexInputMixin
from .chief_exec import ChiefExecMixin
from .chief_proactive import ChiefProactiveMixin
from .chief_proactive_live import ChiefProactiveLiveMixin
from .chief_tasks import ChiefTaskMixin

IMPLEMENTATION_VERSION = "0.3.0"
IMPLEMENTATION_VERSION_LABEL = "v0.3"


class ChiefService(ChiefDuplexInputMixin, ChiefDuplexCoreMixin, ChiefExecMixin, ChiefTaskMixin,
                    ChiefA2AMixin, ChiefChatMixin, ChiefProactiveMixin, ChiefProactiveLiveMixin, ChiefBase):
    """Single owner of persona trials, tasks, approvals, A2A jobs, egress audit and duplex sessions."""

    def __init__(self, config: dict, store, memory, db_path=None, hub: ChiefEventHub | None = None):
        super().__init__(config, store, memory, db_path=db_path, hub=hub)
        self._job_inputs: dict[str, str] = {}
        self._job_input_events: dict[str, object] = {}
        self._realtime_sessions: dict[str, object] = {}
        self._realtime_cleanup_stale()

    def close(self) -> None:
        # Close upstream duplex sockets first so remote concurrency slots are released.
        for session_id, session in list(self._realtime_sessions.items()):
            try:
                if not getattr(session, "finalized", True):
                    self.close_realtime_session(session_id, reason="server_shutdown")
            except Exception:  # noqa: BLE001
                pass
        super().close()


__all__ = [
    "ChiefService",
    "ChiefEventHub",
    "build_chief_adapters",
    "CAPABILITIES",
    "IMPLEMENTATION_VERSION",
    "IMPLEMENTATION_VERSION_LABEL",
]
