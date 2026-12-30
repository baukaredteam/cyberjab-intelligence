"""Pinned MITRE ATT&CK Enterprise v20.2 catalog, loaded offline and fail-closed.

The distilled JSON snapshot in ``data/attack_enterprise_v20_2.json`` carries
every Enterprise technique of the pinned release, including revoked and
deprecated entries with their successor IDs. Loading and validation happen at
import time with no runtime lookups outside the repository file.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, Final

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)
from pydantic import (
    ValidationError as PydanticValidationError,
)

ATTACK_CATALOG_VERSION: Final = "attack-enterprise-20.2"
ATTACK_ID_PATTERN: Final = r"^T[0-9]{4}(\.[0-9]{3})?$"
TECHNIQUE_ID_RE = re.compile(ATTACK_ID_PATTERN)
SOURCE_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
TACTIC_PATTERN = r"^[a-z0-9-]{1,64}$"
DEFAULT_CATALOG_PATH = (
    Path(__file__).resolve().parent / "data" / "attack_enterprise_v20_2.json"
)


class AttackCatalogIntegrityError(ValueError):
    """The pinned ATT&CK snapshot is unreadable or internally inconsistent."""


class AttackTechnique(BaseModel):
    """One distilled Enterprise technique entry."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: Annotated[str, Field(pattern=ATTACK_ID_PATTERN)]
    name: Annotated[str, Field(min_length=1, max_length=200)]
    tactics: tuple[
        Annotated[str, Field(min_length=1, max_length=64, pattern=TACTIC_PATTERN)], ...
    ] = Field(min_length=1)
    isSubTechnique: StrictBool
    revoked: StrictBool
    deprecated: StrictBool
    successors: tuple[Annotated[str, Field(pattern=ATTACK_ID_PATTERN)], ...] = ()

    @field_validator("tactics")
    @classmethod
    def _unique_tactics(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("tactics must be unique")
        return value

    @field_validator("successors")
    @classmethod
    def _unique_successors(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("successors must be unique")
        return value

    @model_validator(mode="after")
    def _check_subtechnique_flag(self) -> AttackTechnique:
        has_dot = "." in self.id
        if has_dot != self.isSubTechnique:
            raise ValueError("isSubTechnique must match the dotted technique ID")
        return self


@dataclass(frozen=True)
class AttackCatalog:
    """Validated map of ATT&CK technique ID to its distilled entry."""

    catalogVersion: str
    sourceUrl: str
    sourceRelease: str
    sourceSha256: str
    techniques: Mapping[str, AttackTechnique]

    def __len__(self) -> int:
        return len(self.techniques)

    def lookup(self, technique_id: str) -> AttackTechnique | None:
        return self.techniques.get(technique_id)

    def validate(self) -> None:
        if self.catalogVersion != ATTACK_CATALOG_VERSION:
            raise AttackCatalogIntegrityError("unexpected catalogVersion")
        if not isinstance(self.sourceUrl, str) or not self.sourceUrl.strip():
            raise AttackCatalogIntegrityError("sourceUrl must be a non-empty string")
        if not isinstance(self.sourceRelease, str) or not self.sourceRelease.strip():
            raise AttackCatalogIntegrityError("sourceRelease must be a non-empty string")
        if not isinstance(self.sourceSha256, str) or not SOURCE_SHA256_RE.match(
            self.sourceSha256
        ):
            raise AttackCatalogIntegrityError("sourceSha256 must be 64 lowercase hex")
        if not isinstance(self.techniques, Mapping) or not self.techniques:
            raise AttackCatalogIntegrityError("techniques must be a non-empty map")
        for key, technique in self.techniques.items():
            if not isinstance(technique, AttackTechnique):
                raise AttackCatalogIntegrityError("technique entry has an invalid type")
            if key != technique.id or not TECHNIQUE_ID_RE.match(key):
                raise AttackCatalogIntegrityError("technique map key/id mismatch")
            if not technique.tactics:
                raise AttackCatalogIntegrityError("technique tactics must not be empty")
            for tactic in technique.tactics:
                if not isinstance(tactic, str) or not re.match(TACTIC_PATTERN, tactic):
                    raise AttackCatalogIntegrityError("technique has an invalid tactic")
                if len(set(technique.tactics)) != len(technique.tactics):
                    raise AttackCatalogIntegrityError("technique tactics must be unique")
            if ("." in technique.id) != technique.isSubTechnique:
                raise AttackCatalogIntegrityError(
                    "isSubTechnique does not match the dotted technique ID"
                )
            if len(set(technique.successors)) != len(technique.successors):
                raise AttackCatalogIntegrityError("successors must be unique")
            for successor in technique.successors:
                if not TECHNIQUE_ID_RE.match(successor):
                    raise AttackCatalogIntegrityError("successor has an invalid ID")
                if successor not in self.techniques:
                    raise AttackCatalogIntegrityError(
                        f"technique {technique.id} references an unknown successor"
                    )


def load_attack_catalog(path: str | Path) -> AttackCatalog:
    """Load and validate the distilled catalog from a local JSON file."""
    try:
        raw_text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise AttackCatalogIntegrityError(f"cannot read attack catalog: {exc}") from exc
    try:
        raw: Any = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise AttackCatalogIntegrityError("attack catalog is not valid JSON") from exc
    if not isinstance(raw, Mapping):
        raise AttackCatalogIntegrityError("attack catalog root must be an object")
    expected_keys = {
        "catalogVersion",
        "sourceUrl",
        "sourceRelease",
        "sourceSha256",
        "techniques",
    }
    if set(raw.keys()) != expected_keys:
        raise AttackCatalogIntegrityError("attack catalog header keys do not match the contract")
    catalog_version = raw["catalogVersion"]
    source_url = raw["sourceUrl"]
    source_release = raw["sourceRelease"]
    source_sha256 = raw["sourceSha256"]
    if not isinstance(catalog_version, str) or not isinstance(source_url, str):
        raise AttackCatalogIntegrityError("attack catalog header values must be strings")
    if not isinstance(source_release, str) or not isinstance(source_sha256, str):
        raise AttackCatalogIntegrityError("attack catalog header values must be strings")
    techniques_raw = raw["techniques"]
    if not isinstance(techniques_raw, list) or not techniques_raw:
        raise AttackCatalogIntegrityError("attack catalog techniques must be a non-empty list")
    techniques: dict[str, AttackTechnique] = {}
    for item in techniques_raw:
        if not isinstance(item, Mapping):
            raise AttackCatalogIntegrityError("attack catalog technique entry must be an object")
        try:
            technique = AttackTechnique.model_validate(item)
        except PydanticValidationError as exc:
            raise AttackCatalogIntegrityError(
                "attack catalog technique entry failed validation"
            ) from exc
        if technique.id in techniques:
            raise AttackCatalogIntegrityError(f"duplicate technique ID {technique.id}")
        techniques[technique.id] = technique
    catalog = AttackCatalog(
        catalogVersion=catalog_version,
        sourceUrl=source_url,
        sourceRelease=source_release,
        sourceSha256=source_sha256,
        techniques=MappingProxyType(techniques),
    )
    catalog.validate()
    return catalog


ATTACK_CATALOG = load_attack_catalog(DEFAULT_CATALOG_PATH)

__all__ = [
    "ATTACK_CATALOG",
    "ATTACK_CATALOG_VERSION",
    "ATTACK_ID_PATTERN",
    "DEFAULT_CATALOG_PATH",
    "AttackCatalog",
    "AttackCatalogIntegrityError",
    "AttackTechnique",
    "load_attack_catalog",
]
