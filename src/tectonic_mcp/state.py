"""Shared process state for a Tectonic MCP server instance."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from .config import Settings
from .workspace import Project, Workspace


@dataclass
class AppState:
    settings: Settings
    workspace: Workspace
    compile_semaphore: asyncio.Semaphore = field(init=False)
    project_locks: dict[str, asyncio.Lock] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        self.compile_semaphore = asyncio.Semaphore(max(1, self.settings.max_concurrent_compiles))

    def project_lock(self, project: Project) -> asyncio.Lock:
        """Return the per-project lock used to serialize builds and artifact reads."""
        key = str(project.root.resolve())
        lock = self.project_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self.project_locks[key] = lock
        return lock
