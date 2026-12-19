"""Service construction and request dependencies for the FastAPI app."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

from fastapi import Request

from companion.agent import CompanionService
from companion.chief import ChiefService
from companion.demo_agent import DemoResearchAgent


@dataclass
class AppServices:
    config: dict
    legacy: CompanionService
    chief: ChiefService
    demo_agent: DemoResearchAgent
    stop_event: threading.Event = field(default_factory=threading.Event)
    _close_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _closed: bool = field(default=False, repr=False)

    def close(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        self.stop_event.set()
        try:
            self.chief.close()
        finally:
            self.legacy.close()


def reset_chief_tables(chief: ChiefService) -> None:
    tables = ["chief_events", "chief_artifacts", "chief_egress_audit", "chief_jobs", "chief_grants",
              "chief_consents", "chief_approvals", "chief_steps", "chief_tasks", "chief_messages",
              "chief_agents", "chief_sessions", "chief_meta", "chief_proactive_runs"]
    with chief.lock:
        for table in tables:
            chief.conn.execute(f"DELETE FROM {table}")
        chief.conn.commit()
    chief._seed_warning = ""
    chief._seed_chief_memories()
    chief._ensure_main_session()


def build_services(config: dict, *, db_path=None, reset: bool = False, port: int | None = None) -> AppServices:
    legacy = CompanionService(config, db_path=db_path, seed=False, create_fresh_session=False)
    chief = ChiefService(config, legacy.store, legacy.memory, db_path=legacy.store.db_path)
    try:
        if reset:
            reset_chief_tables(chief)
        if config.get("chief", {}).get("demo_agent_enabled", True):
            actual_port = int(port or config.get("server", {}).get("port", 8765))
            try:
                chief.ensure_demo_agent(f"http://127.0.0.1:{actual_port}")
            except Exception:  # noqa: BLE001 - demo agent registration must not block startup
                pass
    except Exception:
        chief.close()
        legacy.close()
        raise
    return AppServices(config=config, legacy=legacy, chief=chief, demo_agent=DemoResearchAgent())


def get_services(request: Request) -> AppServices:
    return request.app.state.services


def get_chief(request: Request) -> ChiefService:
    return request.app.state.services.chief


def get_legacy(request: Request) -> CompanionService:
    return request.app.state.services.legacy


def get_demo_agent(request: Request) -> DemoResearchAgent:
    return request.app.state.services.demo_agent
