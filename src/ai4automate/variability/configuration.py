"""A domain configuration: the application-engineering input of the product
line (which features are selected, with which parameter values, for which
domain model)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field


class DomainConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    feature_model: Path
    domain_model: Path
    features: list[str]
    parameters: dict[str, Any] = Field(default_factory=dict)
    base_dir: Path = Path(".")

    @classmethod
    def load(cls, path: str | Path) -> "DomainConfiguration":
        path = Path(path).resolve()
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["base_dir"] = path.parent
        return cls.model_validate(data)

    def resolve(self, relative: str | Path) -> Path:
        return (self.base_dir / relative).resolve()
