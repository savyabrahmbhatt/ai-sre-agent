"""Who gets the incident."""

from pydantic import BaseModel


class Engineer(BaseModel):
    name: str
    team: str
    available: bool = True
    open_incidents: int = 0


ROSTER = [  # example data
    Engineer(name="Asha", team="platform"),
    Engineer(name="Ben", team="platform"),
    Engineer(name="Chen", team="payments"),
    Engineer(name="Divya", team="payments"),
    Engineer(name="Elif", team="storefront"),
    Engineer(name="Farid", team="data"),
]
BACKUP_TEAM = "platform"


def assign(team: str, roster: list[Engineer]) -> Engineer | None:
    """The available engineer on the team with the least on their plate, or a backup."""
    for wanted in (team, BACKUP_TEAM):
        free = [e for e in roster if e.team == wanted and e.available]
        if free:
            chosen = min(free, key=lambda e: e.open_incidents)
            chosen.open_incidents += 1
            return chosen
    return None
