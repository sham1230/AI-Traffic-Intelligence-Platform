"""The reader's preferences, passed to every agent for personalisation.
"""

from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import repository as repo

PROFILE_NAME = "default"


class UserProfile(BaseModel):
    name: str = PROFILE_NAME
    display_name: str = "Commuter"
    preferred_areas: list[str] = Field(default_factory=lambda: ["Toronto", "Mississauga", "Milton"])
    preferred_highways: list[str] = Field(
        default_factory=lambda: ["HWY 401", "HWY 403", "HWY 407", "HWY 410", "HWY 427", "QEW",
                                 "Gardiner Expressway", "Don Valley Parkway"]
    )
    traffic_interests: list[str] = Field(
        default_factory=lambda: ["collisions", "road closures", "construction", "highway congestion", "transit disruptions"]
    )
    reporting_style: Literal["concise", "detailed"] = "concise"

    def to_prompt_dict(self) -> dict:
        """The subset of the profile the agents need (no internal names or ids)."""
        return self.model_dump(exclude={"name"})


def load_user_profile(session: Session | None = None) -> UserProfile:
    """Return the stored profile if there is one, otherwise the defaults above."""
    if session is not None:
        row = repo.get_user_profile(session, PROFILE_NAME)
        if row is not None:
            stored = {
                "preferred_areas": row.preferred_areas,
                "preferred_highways": row.preferred_highways,
                "traffic_interests": row.traffic_interests,
                "reporting_style": row.reporting_style,
                **(row.preferences or {}),  # e.g. {"display_name": "Sam"}
            }
            return UserProfile(**{k: v for k, v in stored.items() if v})
    return UserProfile()
