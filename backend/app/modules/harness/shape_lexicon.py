"""Versioned shape, atom and token lexicon for the M14 assessment core.

Only published NovaSky shapes and the phrases explicitly listed in the M14
specification are included; the unpublished 27+21 phrase lists are not
fabricated. Everything here is static data and compiled regular expressions:
no I/O, no network, no database.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal

SHAPE_LEXICON_VERSION: Final = "shape-lexicon-v1"

AtomKind = Literal[
    "PATH",
    "REGISTRY",
    "COMMAND_FLAG",
    "PROCESS_OR_SERVICE",
    "API_OPERATION",
    "HOST_OR_URL",
    "FILE_OR_OBJECT",
    "EVENT_FIELD",
]
DiscriminatorCode = Literal[
    "DELIVERY_LINEAGE",
    "PROCESS_ANCESTRY",
    "FLEET_OUTLIER",
    "CREDENTIAL_ACCESS_PATH",
    "CHILD_PROCESS_FROM_SERVICE",
    "REMOTE_SERVICE_EXECUTION",
    "FILESYSTEM_CHANGE",
    "NETWORK_DESTINATION",
    "TEMPORAL_SEQUENCE",
]

ATOM_KINDS: Final[tuple[AtomKind, ...]] = (
    "PATH",
    "REGISTRY",
    "COMMAND_FLAG",
    "PROCESS_OR_SERVICE",
    "API_OPERATION",
    "HOST_OR_URL",
    "FILE_OR_OBJECT",
    "EVENT_FIELD",
)

DISCRIMINATOR_CODES: Final[tuple[DiscriminatorCode, ...]] = (
    "DELIVERY_LINEAGE",
    "PROCESS_ANCESTRY",
    "FLEET_OUTLIER",
    "CREDENTIAL_ACCESS_PATH",
    "CHILD_PROCESS_FROM_SERVICE",
    "REMOTE_SERVICE_EXECUTION",
    "FILESYSTEM_CHANGE",
    "NETWORK_DESTINATION",
    "TEMPORAL_SEQUENCE",
)

BANNED_SHAPE_CODES: Final[tuple[str, ...]] = (
    "FIRST_SEEN",
    "NEW_INSTALL",
    "AUTHORIZED_TOOL",
    "APPROVED_ROLLOUT",
    "GENERIC_SUSPICIOUS_LOGIN",
    "IOC_ONLY",
    "TECHNIQUE_RESTATEMENT",
    "ADVISORY_SUMMARY",
)

# English/Russian phrases from the published shapes and M14 spec §5.4 / ticket
# M14-02. Normalized (casefold, collapsed whitespace) before matching.
BANNED_SHAPE_PHRASES: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "FIRST_SEEN": (
            "first seen",
            "first-seen",
            "never seen before",
            "впервые увиден",
        ),
        "NEW_INSTALL": (
            "new install",
            "newly installed",
            "недавно установлен",
            "новая установка",
        ),
        "AUTHORIZED_TOOL": (
            "is this tool authorized",
            "authorized here",
            "разрешён ли инструмент",
        ),
        "APPROVED_ROLLOUT": (
            "rule out the approved rollout",
            "исключить согласованный rollout",
            "approved rollout",
        ),
        "GENERIC_SUSPICIOUS_LOGIN": (
            "watch for suspicious logins",
            "monitor for suspicious activity",
            "подозрительные входы",
        ),
        "IOC_ONLY": ("ioc only", "indicators of compromise only", "только индикаторы"),
        "TECHNIQUE_RESTATEMENT": ("проверить логи на", "пересказ техники"),
        "ADVISORY_SUMMARY": (
            "researchers found",
            "new campaign",
            "advisory",
            "исследователи обнаружили",
            "новая кампания",
        ),
    }
)

WHY_PLACEHOLDERS: Final[tuple[str, ...]] = (
    "why this matters",
    "why it matters",
    "important threat",
    "это важно",
)

CONTRAST_CUES: Final[tuple[str, ...]] = (
    "legitimate",
    "benign",
    "authorized",
    "false positive",
    "легитимн",
    "ложн",
    "безобидн",
)

NEGATIONS: Final[tuple[str, ...]] = (
    "does not",
    "do not",
    "never",
    "without",
    "not",
    "не",
    "без",
)

NOVELTY_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "the", "and", "for", "with", "from", "that", "this", "into", "over",
        "are", "was", "were", "has", "have", "had", "not", "but", "its", "their",
        "they", "them", "then", "than", "when", "where", "which", "who", "how",
        "what", "why", "can", "may", "will", "would", "could", "should", "about",
        "after", "before", "during", "through", "between", "against", "using",
        "used", "also", "more", "most", "some", "such", "only", "very", "each",
        "other", "these", "those", "been", "being", "does", "done", "per", "via",
        "new", "seen", "first", "install", "hunt", "logs", "log", "signal",
        "activity", "behavior", "suspicious", "malicious", "attack", "technique",
        "process", "spawned", "spawning", "command", "file", "host", "user",
        "и", "в", "на", "по", "для", "из", "к", "от", "до", "не", "но",
        "что", "как", "это", "или", "бы", "был", "была", "были", "при", "под",
    }
)

BARE_TOOL_NAMES: Final[frozenset[str]] = frozenset(
    {
        "powershell", "cmd", "winword", "excel", "outlook", "python", "bash",
        "sh", "wscript", "cscript", "mshta", "rundll32", "certutil", "schtasks",
        "reg", "net", "whoami", "curl", "wget", "ssh", "psexec", "nmap",
        "mimikatz", "procdump", "nltest", "netstat", "tasklist", "sc",
    }
)

GENERIC_ATOM_WORDS: Final[frozenset[str]] = frozenset(
    {
        "suspicious", "login", "logins", "activity", "malicious", "anomaly",
        "anomalous", "unusual", "unknown", "behavior", "event", "events", "log",
        "logs", "alert", "alerts", "threat", "attack", "technique", "campaign",
        "advisory", "researchers", "found", "installed", "install", "first",
        "seen", "authorized", "approved", "rollout", "watch", "monitor",
        "encoded", "interpreter", "attachment", "phishing", "beacon", "loader",
        "dropper", "signal", "triage", "telemetry", "windows", "linux", "user",
    }
)

_PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\(?:[^\s\"'`<>();,|]+\\?)*|"
    r"\\\\(?:[^\s\"'`<>();,|]+\\?)+|(?:/[A-Za-z0-9._-]+){2,})"
)
_REGISTRY_RE = re.compile(r"\b(?:HKLM|HKCU|HKCR|HKU|HKEY_[A-Z_]+)\\[^\s\"'`<>();,|]+")
_FLAG_RE = re.compile(
    r"(?<![A-Za-z0-9_/.-])(?:--[A-Za-z][A-Za-z0-9_-]{1,}|-[A-Za-z]{1,20}|/[A-Za-z]{1,12})"
    r"(?![A-Za-z0-9_-])"
)
_PROCESS_RE = re.compile(
    r"\b[A-Za-z0-9_][A-Za-z0-9_.-]{0,120}\."
    r"(?:exe|dll|ps1|bat|cmd|scr|vbs|js|msi|svc|com|pif)\b",
    re.IGNORECASE,
)
_API_RE = re.compile(
    r"\b(?:Nt|Zw|Create|Open|Write|Read|Virtual|Reg|Set|Get|Start|Stop|Delete|"
    r"Allocate|Map|Load|Inject|Enum|Query|WinHttp|Http|Internet|Net|Lsa|Wmi|"
    r"URLDownloadToFile|Invoke|New)[A-Z][A-Za-z0-9]{3,}\b"
)
_HOST_RE = re.compile(
    r"(?<![A-Za-z0-9._-])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}\b",
    re.IGNORECASE,
)
_IPV4_RE = re.compile(r"(?<![0-9.])(?:\d{1,3}\.){3}\d{1,3}(?![0-9.])")
_FILE_RE = re.compile(
    r"\b[A-Za-z0-9_][A-Za-z0-9_.-]{0,120}\."
    r"(?:pdf|docx?|xlsx?|pptx?|zip|rar|7z|bin|dat|txt|json|xml|log|ps1|vbs|"
    r"js|hta|lnk|iso|img|msg|eml|pem|key|cfg|ini|ya?ml|conf|sql|db|tmp|bak)\b",
    re.IGNORECASE,
)
_EVENT_FIELD_RE = re.compile(
    r"(?<![A-Za-z0-9_.:\\/])([A-Za-z_][A-Za-z0-9_.-]{0,99})\s*[=:]\s*(?!//)(?=['\"\dA-Za-z_\\/])"
)
_BACKTICK_RE = re.compile(r"`[^`]*`")
_TECHNIQUE_ID_RE = re.compile(r"\bT[0-9]{4}(?:\.[0-9]{3})?\b", re.IGNORECASE)
_TIME_WINDOW_RE = re.compile(
    r"^(?:within\s+)?\d+\s*(?:seconds?|minutes?|hours?|hrs?|days?|weeks?|months?|[smhd])$",
    re.IGNORECASE,
)
_EXACT_FIELD_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,99}$")
_SNAKE_FIELD_RE = re.compile(r"^[a-z][a-z0-9]*_[a-z0-9_]+$")
_KNOWN_EVENT_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "Image", "ParentImage", "CommandLine", "TargetImage", "User", "EventID",
        "ProcessId", "ParentProcessId", "AccountName", "ComputerName", "FileName",
        "ProcessName", "SourceIp", "DestinationIp", "HostName", "Command",
        "Scope", "Source", "Destination", "Protocol",
    }
)
_UNSAFE_TEXT_RE = re.compile(
    r"https?://|www\.|[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]"
)
_IOC_RE = re.compile(
    r"\b[0-9a-f]{32}\b|\b[0-9a-f]{40}\b|\b[0-9a-f]{64}\b|"
    r"(?<![0-9.])(?:\d{1,3}\.){3}\d{1,3}(?![0-9.])|"
    r"(?<![A-Za-z0-9._-])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}\b",
    re.IGNORECASE,
)
_RESTATEMENT_PATTERN_RE = re.compile(
    r"(?:\b(?:check|hunt)\s+(?:logs?\s+)?for\s+|"
    r"\u043f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c\s+"
    r"\u043b\u043e\u0433\u0438\s+\u043d\u0430\s+)"
    r"T[0-9]{4}(?:\.[0-9]{3})?\b",
    re.IGNORECASE,
)
_ADVISORY_PHRASES: Final[tuple[str, ...]] = (
    "researchers found", "new campaign", "advisory",
    "исследователи обнаружили", "новая кампания",
)
_DASH_RE = re.compile(r"[\u2010-\u2015\u2212\ufe63\uff0d]")


@dataclass(frozen=True)
class ShapeLexicon:
    """Versioned immutable lexicon for atom extraction and quality checks."""

    version: str = SHAPE_LEXICON_VERSION
    banned_shape_codes: tuple[str, ...] = BANNED_SHAPE_CODES
    banned_shape_phrases: Mapping[str, tuple[str, ...]] = BANNED_SHAPE_PHRASES
    atom_kinds: tuple[str, ...] = ATOM_KINDS
    discriminator_codes: tuple[str, ...] = DISCRIMINATOR_CODES
    why_placeholders: tuple[str, ...] = WHY_PLACEHOLDERS
    contrast_cues: tuple[str, ...] = CONTRAST_CUES
    negations: tuple[str, ...] = NEGATIONS
    novelty_stopwords: frozenset[str] = NOVELTY_STOPWORDS
    bare_tool_names: frozenset[str] = BARE_TOOL_NAMES
    generic_atom_words: frozenset[str] = GENERIC_ATOM_WORDS


SHAPE_LEXICON = ShapeLexicon()


def normalize_text(value: str) -> str:
    """NFKC/casefold, unify dashes, strip combining marks and collapse whitespace."""
    folded = _DASH_RE.sub("-", unicodedata.normalize("NFKC", value).casefold())
    decomposed = unicodedata.normalize("NFD", folded)
    stripped = "".join(char for char in decomposed if unicodedata.category(char) != "Mn")
    return " ".join(unicodedata.normalize("NFC", stripped).split())


def matched_banned_shapes(text: str, *, lexicon: ShapeLexicon = SHAPE_LEXICON) -> tuple[str, ...]:
    """Return the banned-shape codes whose published phrases occur in text."""
    normalized = f" {normalize_text(text)} "
    codes: list[str] = []
    for code in lexicon.banned_shape_codes:
        for phrase in lexicon.banned_shape_phrases.get(code, ()):
            if re.search(rf"(?<!\w){re.escape(normalize_text(phrase))}(?!\w)", normalized):
                codes.append(code)
                break
    if _RESTATEMENT_PATTERN_RE.search(normalized) and "TECHNIQUE_RESTATEMENT" not in codes:
        codes.append("TECHNIQUE_RESTATEMENT")
    return tuple(sorted(set(codes)))


def has_unsafe_text(text: str) -> bool:
    """Links and zero-width/bidi characters are never allowed in v2 text."""
    return bool(_UNSAFE_TEXT_RE.search(text))


def novelty_tokens(statement: str, *, lexicon: ShapeLexicon = SHAPE_LEXICON) -> set[str]:
    """Normalized alphanumeric tokens for tenant novelty Jaccard similarity."""
    return {
        token
        for token in re.findall(r"[a-z0-9]{3,}", statement.casefold())
        if token not in lexicon.novelty_stopwords
    }


__all__ = [
    "ATOM_KINDS",
    "BANNED_SHAPE_CODES",
    "BANNED_SHAPE_PHRASES",
    "CONTRAST_CUES",
    "DISCRIMINATOR_CODES",
    "NEGATIONS",
    "NOVELTY_STOPWORDS",
    "SHAPE_LEXICON",
    "SHAPE_LEXICON_VERSION",
    "WHY_PLACEHOLDERS",
    "AtomKind",
    "DiscriminatorCode",
    "ShapeLexicon",
    "has_unsafe_text",
    "matched_banned_shapes",
    "normalize_text",
    "novelty_tokens",
]
