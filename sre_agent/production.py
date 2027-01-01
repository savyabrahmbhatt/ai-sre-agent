"""Simulated production on disk, so it outlives the agent as real production would.

It has its own database file. The agent can't update production and its own checkpoint in one
transaction, and sharing a file would hide that problem.
"""

import sqlite3
from pathlib import Path

from pydantic import TypeAdapter

from .scenarios import start
from .world import World

WORLD = TypeAdapter(World)


class Production:
    def __init__(self, path: Path):
        # LangGraph runs steps in worker threads. Each statement commits on its own.
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS incidents (id INTEGER PRIMARY KEY, world TEXT)")

    def open(self, *scenarios: str) -> int:
        body = self._dump(start(*scenarios))
        return self.db.execute("INSERT INTO incidents (world) VALUES (?)", (body,)).lastrowid

    def ids(self) -> list[int]:
        return [row[0] for row in self.db.execute("SELECT id FROM incidents ORDER BY id")]

    def load(self, incident: int) -> World:
        query = "SELECT world FROM incidents WHERE id = ?"
        world = WORLD.validate_json(self.db.execute(query, (incident,)).fetchone()[0])

        def save() -> None:
            # One row holds the state and the keys already used, so they can't disagree.
            change = "UPDATE incidents SET world = ? WHERE id = ?"
            self.db.execute(change, (self._dump(world), incident))

        world.on_change = save
        return world

    def close(self) -> None:
        self.db.close()

    @staticmethod
    def _dump(world: World) -> str:
        return WORLD.dump_json(world, exclude={"on_change"}).decode()
