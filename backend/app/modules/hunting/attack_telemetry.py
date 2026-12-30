"""Versioned starting telemetry catalog for M14 assessments.

``attack-telemetry-v1`` maps a small, reviewed set of active ATT&CK techniques
to the source, normalized source aliases, purpose and exact fields a hunt
needs. The catalog is validated at import against the pinned ATT&CK catalog.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Annotated, Final, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic import (
    ValidationError as PydanticValidationError,
)

from app.modules.hunting.attack_catalog import (
    ATTACK_CATALOG,
    ATTACK_ID_PATTERN,
    AttackCatalog,
)
from app.modules.hunting.hypothesis_assessment import ExactFieldName

ATTACK_TELEMETRY_VERSION: Final = "attack-telemetry-v1"
_SOURCE_TOKEN_PATTERN = r"^[a-z0-9]+(?:_[a-z0-9]+)*$"
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

Purpose = Literal[
    "PROCESS",
    "FILE",
    "NETWORK",
    "IDENTITY",
    "AUTH",
    "DNS",
    "EMAIL",
    "CLOUD_AUDIT",
    "OTHER",
]
TelemetrySource = Annotated[
    str, Field(min_length=1, max_length=80, pattern=_SOURCE_TOKEN_PATTERN)
]
TelemetryField = ExactFieldName


class TelemetryCatalogIntegrityError(ValueError):
    """The telemetry catalog is unreadable or internally inconsistent."""


def normalize_source_token(value: str) -> str:
    """Normalize a source/alias token: trim, casefold, underscores, max 80.

    Beyond the literal ticket steps the result also drops leading/trailing
    underscores, including any underscore exposed by the 80-character cut, so
    every non-empty result is a fixed point of this function and a valid
    ``SourceToken`` (lowercase alphanumerics joined by single underscores,
    1..80 characters). Input with no alphanumeric content yields ``""``, which
    is not a valid token and is rejected by every ``SourceToken`` consumer.
    """
    if not isinstance(value, str):
        raise TypeError("source token must be a string")
    folded = value.strip().casefold()
    collapsed = _NON_ALNUM_RE.sub("_", folded).strip("_")
    return collapsed[:80].rstrip("_")


class TelemetrySourceSpec(BaseModel):
    """One source requirement for a technique, scoped to exact field names."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: TelemetrySource
    aliases: tuple[TelemetrySource, ...] = Field(default=(), max_length=10)
    purpose: Purpose
    fields: tuple[TelemetryField, ...] = Field(default=(), max_length=10)

    @field_validator("source")
    @classmethod
    def _source_is_normalized(cls, value: str) -> str:
        if normalize_source_token(value) != value:
            raise ValueError("source must already be a normalized token")
        return value

    @field_validator("aliases")
    @classmethod
    def _aliases_are_normalized(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for alias in value:
            if normalize_source_token(alias) != alias:
                raise ValueError("aliases must already be normalized tokens")
        if len(set(value)) != len(value):
            raise ValueError("aliases must be unique")
        return value

    @field_validator("fields")
    @classmethod
    def _fields_are_unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("fields must be unique")
        return value

    @model_validator(mode="after")
    def _aliases_do_not_repeat_source(self) -> Self:
        if self.source in self.aliases:
            raise ValueError("aliases must not repeat the source token")
        return self


class TelemetryTechniqueSpec(BaseModel):
    """Validated telemetry requirements for one active ATT&CK technique."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal["attack-telemetry-v1"] = "attack-telemetry-v1"
    techniqueId: Annotated[str, Field(pattern=ATTACK_ID_PATTERN)]
    requirements: tuple[TelemetrySourceSpec, ...] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def _check_catalog_membership(self) -> Self:
        sources = [requirement.source for requirement in self.requirements]
        if len(set(sources)) != len(sources):
            raise ValueError("requirement sources must be unique")
        entry = ATTACK_CATALOG.lookup(self.techniqueId)
        if entry is None:
            raise ValueError("techniqueId is unknown in ATTACK_CATALOG")
        if entry.revoked or entry.deprecated:
            raise ValueError("techniqueId must be active in ATTACK_CATALOG")
        return self


def validate_telemetry_catalog(
    rows: Mapping[str, TelemetryTechniqueSpec] | Iterable[TelemetryTechniqueSpec],
    *,
    attack_catalog: AttackCatalog | None = None,
) -> Mapping[str, TelemetryTechniqueSpec]:
    """Validate a telemetry catalog (mapping or row sequence) fail-closed."""
    catalog = ATTACK_CATALOG if attack_catalog is None else attack_catalog
    pairs: list[tuple[object, object]] = (
        list(rows.items())
        if isinstance(rows, Mapping)
        else [(None, row) for row in rows]
    )
    validated: dict[str, TelemetryTechniqueSpec] = {}
    for key, raw_row in pairs:
        if not isinstance(raw_row, TelemetryTechniqueSpec):
            raise TelemetryCatalogIntegrityError("telemetry row has an invalid type")
        try:
            row = TelemetryTechniqueSpec.model_validate(raw_row.model_dump(mode="python"))
        except PydanticValidationError as exc:
            raise TelemetryCatalogIntegrityError(
                "telemetry row failed validation"
            ) from exc
        if key is not None and key != row.techniqueId:
            raise TelemetryCatalogIntegrityError("telemetry row key mismatch")
        if row.techniqueId in validated:
            raise TelemetryCatalogIntegrityError(
                f"duplicate telemetry row for {row.techniqueId}"
            )
        entry = catalog.lookup(row.techniqueId)
        if entry is None:
            raise TelemetryCatalogIntegrityError(
                f"unknown ATT&CK technique {row.techniqueId}"
            )
        if entry.revoked or entry.deprecated:
            raise TelemetryCatalogIntegrityError(
                f"inactive ATT&CK technique {row.techniqueId}"
            )
        validated[row.techniqueId] = row
    if not validated:
        raise TelemetryCatalogIntegrityError("telemetry catalog must not be empty")
    return MappingProxyType(validated)


def _row(
    technique_id: str,
    *,
    source: str,
    aliases: tuple[str, ...],
    purpose: Purpose,
    fields: tuple[str, ...],
) -> TelemetryTechniqueSpec:
    return TelemetryTechniqueSpec(
        version=ATTACK_TELEMETRY_VERSION,
        techniqueId=technique_id,
        requirements=(
            TelemetrySourceSpec(
                source=source,
                aliases=aliases,
                purpose=purpose,
                fields=fields,
            ),
        ),
    )


_WINDOWS_SYSMON_ALIASES = ("sysmon", "microsoft_sysmon")
_PROXY_ALIASES = ("web_proxy", "squid")

_STARTING_ROWS: tuple[TelemetryTechniqueSpec, ...] = (
    _row(
        "T1566.001",
        source="windows_sysmon",
        aliases=_WINDOWS_SYSMON_ALIASES,
        purpose="PROCESS",
        fields=("ParentImage", "Image", "CommandLine"),
    ),
    _row(
        "T1059.001",
        source="windows_sysmon",
        aliases=_WINDOWS_SYSMON_ALIASES,
        purpose="PROCESS",
        fields=("Image", "CommandLine", "ParentImage", "User"),
    ),
    _row(
        "T1053.005",
        source="windows_sysmon",
        aliases=_WINDOWS_SYSMON_ALIASES,
        purpose="PROCESS",
        fields=("Image", "CommandLine", "ParentImage", "User"),
    ),
    _row(
        "T1071.001",
        source="proxy",
        aliases=_PROXY_ALIASES,
        purpose="NETWORK",
        fields=("src_ip", "url", "method", "bytes_out", "user_agent"),
    ),
    _row(
        "T1003.001",
        source="windows_sysmon",
        aliases=_WINDOWS_SYSMON_ALIASES,
        purpose="PROCESS",
        fields=("Image", "CommandLine", "ParentImage", "TargetImage"),
    ),
)

ATTACK_TELEMETRY: Mapping[str, TelemetryTechniqueSpec] = validate_telemetry_catalog(
    _STARTING_ROWS
)


def lookup_telemetry(technique_id: str) -> TelemetryTechniqueSpec | None:
    """Return the telemetry spec for an exact technique ID, or None."""
    return ATTACK_TELEMETRY.get(technique_id)


__all__ = [
    "ATTACK_TELEMETRY",
    "ATTACK_TELEMETRY_VERSION",
    "TelemetryCatalogIntegrityError",
    "TelemetrySourceSpec",
    "TelemetryTechniqueSpec",
    "lookup_telemetry",
    "normalize_source_token",
    "validate_telemetry_catalog",
]
