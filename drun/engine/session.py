"""Case-scoped actor clients. Actor credentials come from the host environment."""
from __future__ import annotations

from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from drun.engine.http import HTTPClient


class Actor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str
    headers: dict[str, str] = Field(default_factory=dict)
    variables: dict = Field(default_factory=dict)

    @field_validator("base_url")
    @classmethod
    def validate_base(cls, value):
        u = urlsplit(value)
        if not u.hostname or u.scheme not in ("http", "https") or u.username or u.query or u.fragment:
            raise ValueError("Invalid actor origin")
        return value


class ActorClient(HTTPClient):
    def request(self, req):
        path = req["path"]
        if not path.startswith("/") or path.startswith("//") or "\\" in path:
            raise ValueError("Actor requests require a relative /path")
        return super().request(dict(req, allow_redirects=False))
