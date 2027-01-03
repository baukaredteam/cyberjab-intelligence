"""Hunt log onboarding: EVENT NAME groups, hard redaction, structure-only AI."""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import subprocess
import time
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import AppEnv
from app.core.errors import AppError, ConflictError, ForbiddenError, NotFoundError
from app.integrations.field_suggestion_port.port import MAX_EXCERPT, FieldSuggestionPort
from app.main import create_app
from app.modules.customers import field_onboarding
from app.modules.customers.field_onboarding import (
    FieldSuggestionOut,
    FieldSuggestionSetIn,
    RevisionProposalRequest,
    SuggestedField,
    get_suggestion,
    redact_text,
)
from app.modules.hunting import log_onboarding as hunt
from app.modules.hunting.log_onboarding import (
    HuntFieldOut,
    HuntLogStructureOut,
    HuntLogUploadIn,
    HuntSuggestionOut,
    RedactionConfirmIn,
)
from tests.conftest import build_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0051"

CANARY_IP = "10.20.30.40"
CANARY_IP_2 = "10.20.30.41"
CANARY_IP_3 = "10.20.30.42"
CANARY_IP_4 = "10.20.30.43"
CANARY_USER = "alice.hunt"
CANARY_USER_2 = "bob.hunt"
CANARY_USER_3 = "carol.hunt"
CANARY_DOMAIN = "corp.example.test"
CANARY_UUID = "550e8400-e29b-41d4-a716-446655440000"
CANARY_VALUES = (
    CANARY_IP,
    CANARY_IP_2,
    CANARY_IP_3,
    CANARY_IP_4,
    CANARY_USER,
    CANARY_USER_2,
    CANARY_USER_3,
    CANARY_DOMAIN,
    CANARY_UUID,
)
CANARY_IPV6 = "2001:db8:0:1::42"
CANARY_IPV6_2 = "fe80::1ff:fe23:4567:890a"
CANARY_EMAIL = "ivan.hunt@corp.example.test"
CANARY_FREE_USER = "svc.backup.hunt"
CANARY_EVENT_NAME = "SYNTHETIC_EVENT_NAME_CANARY"
EXTENDED_CANARIES = (
    CANARY_IPV6,
    CANARY_IPV6_2,
    CANARY_EMAIL,
    CANARY_FREE_USER,
    CANARY_EVENT_NAME,
)
RAW_LOG_EXTENDED = (
    f'eventName="{CANARY_EVENT_NAME}" srcip={CANARY_IPV6} dstip={CANARY_IPV6_2} '
    f'srcuser={CANARY_FREE_USER} '
    f'message="login for {CANARY_FREE_USER} from {CANARY_IPV6} '
    f'email {CANARY_EMAIL}" action=success\n'
    "\n"
    f'eventName="User Login" srcip={CANARY_IP} srcuser={CANARY_USER} '
    f'domain={CANARY_DOMAIN} session={CANARY_UUID} action=success\n'
)
LOG_SOURCE_TYPE = "Linux Server Auth Logs"
RAW_LOG = (
    f'eventName="User Login" srcip={CANARY_IP} dstip={CANARY_IP_2} '
    f"srcuser={CANARY_USER} domain={CANARY_DOMAIN} session={CANARY_UUID} "
    "action=success\n"
    "\n"
    f'eventName="User Login" srcip={CANARY_IP_3} dstip={CANARY_IP_4} '
    f"srcuser={CANARY_USER_2} action=failure\n"
    "\n"
    f'eventName="Password Reset" srcip=10.20.30.44 user={CANARY_USER_3} '
    f"domain={CANARY_DOMAIN} action=success\n"
)

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-0000000a0a01")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-0000000a0b01")
PROPOSER_A = uuid.UUID("00000000-0000-4000-8000-0000000a1a01")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-0000000a2a01")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-0000000a3a01")
REVIEWER_B = uuid.UUID("00000000-0000-4000-8000-0000000a4b01")


def _identity(
    user_id: uuid.UUID, roles: Sequence[str], customers: Sequence[uuid.UUID]
) -> Identity:
    return Identity(
        user_id=user_id,
        email=f"m10-{user_id.hex[-8:]}@test.local",
        display_name="M10-02 synthetic user",
        roles=tuple(roles),
        customer_ids=tuple(customers),
    )


def _encode(text_value: str, filename: str = "hunt-auth.log") -> str:
    return base64.b64encode(text_value.encode("utf-8")).decode("ascii")


def _upload_body(
    text_value: str = RAW_LOG, *, log_source_type: str = LOG_SOURCE_TYPE
) -> HuntLogUploadIn:
    return HuntLogUploadIn(
        filename="hunt-auth.log",
        contentType="text/plain",
        contentBase64=_encode(text_value),
        logSourceType=log_source_type,
    )


class SpyPort:
    """Echoes the structure as a field set and records every call."""

    def __init__(self, *, mutate: bool = False, leak_examples: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.mutate = mutate
        self.leak_examples = leak_examples

    def propose(self, redacted_excerpt: str, detected_format: str) -> FieldSuggestionSetIn:
        self.calls.append((redacted_excerpt, detected_format))
        payload = json.loads(redacted_excerpt)
        fields: list[SuggestedField] = []
        for item in payload["fields"]:
            name = str(item["name"])
            kind = str(item["type"])
            aliases = list(item.get("aliases", []))
            pii = bool(item["pii"])
            if self.mutate and name == "action":
                kind = "text"
                aliases = ["disposition"]
                pii = True
            if self.mutate and name == "eventName":
                aliases = ["event_name"]
            examples = ["***"]
            if self.leak_examples:
                examples = [CANARY_IP, CANARY_DOMAIN, CANARY_UUID]
            fields.append(
                SuggestedField(
                    name=name,
                    type=kind,  # type: ignore[arg-type]
                    examples=examples,
                    aliases=aliases,
                    pii=pii,
                )
            )
        return FieldSuggestionSetIn(
            sourceCategory=str(payload["sourceCategory"]),
            product=str(payload["product"]),
            fields=fields,
        )


def _assert_port_is_protocol(port: SpyPort) -> FieldSuggestionPort:
    assert isinstance(port, FieldSuggestionPort)
    return port


def test_hunt_profile_is_strict_and_m7b_defaults_are_unchanged() -> None:
    legacy = field_onboarding.LEGACY_ONBOARDING_PROFILE
    profile = field_onboarding.HUNT_ONBOARDING_PROFILE
    assert (legacy.mask_ips, legacy.mask_usernames, legacy.mask_domains, legacy.mask_uuids) == (
        False,
        False,
        False,
        False,
    )
    assert (profile.mask_ips, profile.mask_usernames) == (True, True)

    sample = (
        f"user={CANARY_USER} password=Hunter2 srcip={CANARY_IP} "
        f"domain={CANARY_DOMAIN} session={CANARY_UUID}"
    )
    default_redacted = redact_text(sample)
    assert "Hunter2" not in default_redacted
    assert CANARY_IP in default_redacted
    assert CANARY_USER in default_redacted

    strict = redact_text(
        sample,
        mask_ips=profile.mask_ips,
        mask_usernames=profile.mask_usernames,
        mask_domains=profile.mask_domains,
        mask_uuids=profile.mask_uuids,
    )
    for canary in (CANARY_IP, CANARY_USER, CANARY_DOMAIN, CANARY_UUID):
        assert canary not in strict
    assert "Hunter2" not in strict
    assert strict.count("***") >= 4

    defaults = field_onboarding.SuggestionRequest()
    assert defaults.maskIps is False and defaults.maskUsernames is False


def test_hunt_field_dto_rejects_raw_examples() -> None:
    good = HuntFieldOut(name="srcip", type="ip", examples=["***"], pii=True)
    assert good.examples == ["***"]
    with pytest.raises(ValidationError):
        HuntFieldOut(name="srcip", type="ip", examples=[CANARY_IP], pii=True)
    with pytest.raises(ValidationError):
        HuntFieldOut(name="user", type="keyword", examples=["alice"], pii=True)
    with pytest.raises(ValidationError):
        HuntLogUploadIn(
            filename="a.log",
            contentType="text/plain",
            contentBase64="YQ==",
        )
    with pytest.raises(ValidationError):
        HuntLogUploadIn(
            filename="a.log",
            contentType="text/plain",
            contentBase64="YQ==",
            logSourceType="   ",
        )


def test_redaction_confirmation_requires_a_reviewer_identity() -> None:
    digest = "a" * 64
    with pytest.raises(ValidationError):
        RedactionConfirmIn.model_validate({"expectedSourceDigest": digest})
    with pytest.raises(ValidationError):
        RedactionConfirmIn.model_validate({"reviewerId": str(uuid.uuid4())})
    with pytest.raises(ValidationError):
        RedactionConfirmIn.model_validate(
            {"reviewerId": str(uuid.uuid4()), "expectedSourceDigest": "short"}
        )
    parsed = RedactionConfirmIn.model_validate(
        {"reviewerId": str(uuid.uuid4()), "expectedSourceDigest": digest}
    )
    assert parsed.rationale == ""


def test_structure_groups_event_names_and_hides_every_value() -> None:
    profile = field_onboarding.HUNT_ONBOARDING_PROFILE
    redacted = redact_text(
        RAW_LOG,
        mask_ips=profile.mask_ips,
        mask_usernames=profile.mask_usernames,
        mask_domains=profile.mask_domains,
        mask_uuids=profile.mask_uuids,
    )
    draft = hunt.build_hunt_structure(
        redacted,
        log_source_type=LOG_SOURCE_TYPE,
        source_digest="a" * 64,
    )
    assert draft.detected_format == "key_value"
    assert list(draft.event_names) == ["event-1", "event-2"]
    fields = {field.name: field for field in draft.fields}
    assert set(fields) >= {
        "eventName",
        "srcip",
        "dstip",
        "srcuser",
        "user",
        "domain",
        "session",
        "action",
    }
    for field in draft.fields:
        assert field.examples == ["***"]
    for pii_name in ("srcip", "dstip", "srcuser", "user", "domain", "session"):
        assert fields[pii_name].pii is True
        assert fields[pii_name].type in {"ip", "keyword"}
    assert fields["action"].pii is False
    assert fields["action"].type == "keyword"

    out = draft.to_out(
        upload_id=uuid.uuid4(),
        thread_id=uuid.uuid4(),
        customer_id=CUSTOMER_A,
        log_source_type=LOG_SOURCE_TYPE,
        source_digest="a" * 64,
        redaction_confirmed=False,
        status="PROPOSED",
    )
    serialized = out.model_dump_json()
    for canary in CANARY_VALUES:
        assert canary not in serialized
    assert "success" not in serialized and "failure" not in serialized


def test_group_event_names_reads_json_event_name_variants() -> None:
    document = json.dumps(
        [
            {"EVENT NAME": "Login Success", "srcip": CANARY_IP, "username": CANARY_USER},
            {"event_name": "Logout", "srcip": CANARY_IP_2, "user": CANARY_USER_2},
            {"eventName": "Login Success", "srcip": CANARY_IP_3, "user": CANARY_USER_3},
            {"other": "no-event-name"},
        ]
    )
    profile = field_onboarding.HUNT_ONBOARDING_PROFILE
    redacted = redact_text(
        document,
        mask_ips=profile.mask_ips,
        mask_usernames=profile.mask_usernames,
        mask_domains=profile.mask_domains,
        mask_uuids=profile.mask_uuids,
    )
    draft = hunt.build_hunt_structure(
        redacted,
        log_source_type="QRadar Events",
        source_digest="b" * 64,
    )
    assert list(draft.event_names) == ["event-1", "event-2"]
    for field in draft.fields:
        assert field.examples == ["***"]


def test_port_payload_is_structure_only_and_bounded() -> None:
    profile = field_onboarding.HUNT_ONBOARDING_PROFILE
    redacted = redact_text(
        RAW_LOG,
        mask_ips=profile.mask_ips,
        mask_usernames=profile.mask_usernames,
        mask_domains=profile.mask_domains,
        mask_uuids=profile.mask_uuids,
    )
    draft = hunt.build_hunt_structure(
        redacted, log_source_type=LOG_SOURCE_TYPE, source_digest="c" * 64
    )
    out = draft.to_out(
        upload_id=uuid.uuid4(),
        thread_id=uuid.uuid4(),
        customer_id=CUSTOMER_A,
        log_source_type=LOG_SOURCE_TYPE,
        source_digest="c" * 64,
        redaction_confirmed=True,
        status="PROPOSED",
    )
    payload = hunt.structure_port_payload(out)
    assert len(payload) <= MAX_EXCERPT
    for canary in CANARY_VALUES:
        assert canary not in payload
    assert "success" not in payload and "failure" not in payload
    body = json.loads(payload)
    assert set(body) == {
        "sourceCategory",
        "product",
        "logSourceType",
        "eventNames",
        "fields",
    }
    assert body["eventNames"] == ["event-1", "event-2"]
    assert all(field["examples"] == ["***"] for field in body["fields"])
    assert "eventName=" not in payload and "srcip=" not in payload


def _hunt_redact(text_value: str) -> str:
    profile = field_onboarding.HUNT_ONBOARDING_PROFILE
    return redact_text(
        text_value,
        mask_ips=profile.mask_ips,
        mask_usernames=profile.mask_usernames,
        mask_domains=profile.mask_domains,
        mask_uuids=profile.mask_uuids,
        mask_event_names=profile.mask_event_names,
    )


@pytest.mark.parametrize(
    "token",
    [
        "abc.def." * 15000,
        "abc.def-ghi_" * 12000,
    ],
)
def test_redact_text_handles_long_dotted_tokens_in_linear_time(token: str) -> None:
    sample = f"{token} {CANARY_EMAIL} {token}"
    started = time.perf_counter()
    redacted = _hunt_redact(sample)
    elapsed = time.perf_counter() - started
    assert elapsed < 1.0, f"redaction took {elapsed:.3f}s"
    assert CANARY_EMAIL not in redacted
    assert "***" in redacted


def test_redact_text_masks_sshd_usernames_and_preserves_kv_structure() -> None:
    sshd_alice = (
        "Dec 23 10:00:00 web01 sshd[1234]: Failed password for alice "
        "from 203.0.113.7 port 22 ssh2"
    )
    alice_out = _hunt_redact(sshd_alice)
    assert "alice" not in alice_out
    assert alice_out == (
        "Dec 23 10:00:00 web01 sshd[1234]: Failed password for *** "
        "from *** port 22 ssh2"
    )

    sshd_admin = (
        "Dec 23 10:00:00 web01 sshd[1234]: Failed password for invalid user admin "
        "from 2001:db8::9 port 22 ssh2"
    )
    admin_out = _hunt_redact(sshd_admin)
    assert "admin" not in admin_out
    assert admin_out == (
        "Dec 23 10:00:00 web01 sshd[1234]: Failed password for invalid user *** "
        "from *** port 22 ssh2"
    )

    prose = 'message="login for admin from host" action=success'
    prose_out = _hunt_redact(prose)
    assert "admin" not in prose_out
    assert prose_out == 'message="login for *** from host" action=success'

    for username in ("tom", "user1", "bob"):
        assert _hunt_redact(f"login for {username}") == "login for ***"

    kv = _hunt_redact("eventName=User Login srcuser=alice action=success")
    assert "User Login" not in kv
    assert "alice" not in kv
    assert kv == "eventName=event-1 srcuser=*** action=success"

    failed = _hunt_redact("Failed login srcuser=alice action=success")
    assert failed == "Failed login srcuser=*** action=success"
    assert "***=***" not in failed


def test_redact_text_masks_ipv4_embedded_ipv6_in_full() -> None:
    samples = (
        "::ffff:192.0.2.128",
        "64:ff9b::192.0.2.33",
        "2001:db8::192.0.2.33",
        "0:0:0:0:0:ffff:192.0.2.128",
        "::192.0.2.33",
    )
    for raw in samples:
        out = _hunt_redact(f"srcip={raw} action=success")
        assert out == "srcip=*** action=success", raw
        assert ".0.2." not in out
    assert _hunt_redact("dstip=2001:db8::42") == "dstip=***"


def test_redact_text_masks_extended_username_keys_and_hunt_pii_names() -> None:
    raw = (
        "src_user=bob0 srcuser=bob2 sourceuser=bob3 userid=bob4 "
        "user_name=bob5 login=bob6 dst_user=bob7 destinationuser=bob8 "
        "action=success"
    )
    redacted = _hunt_redact(raw)
    for value in ("bob0", "bob2", "bob3", "bob4", "bob5", "bob6", "bob7", "bob8"):
        assert value not in redacted, value
    for key in (
        "src_user",
        "srcuser",
        "sourceuser",
        "userid",
        "user_name",
        "login",
        "dst_user",
        "destinationuser",
    ):
        assert f"{key}=***" in redacted, key
    assert "action=success" in redacted
    for name in (
        "src_user",
        "dst_user",
        "sourceuser",
        "destinationuser",
        "userid",
        "user_name",
        "login",
    ):
        assert hunt._is_hunt_pii(name) is True, name


def test_redact_text_normalizes_event_name_quoted_colon_unquoted_and_csv_forms() -> None:
    cases = (
        (
            '"EVENT NAME"="User Login" srcuser=alice',
            '"EVENT NAME"="event-1" srcuser=***',
        ),
        ("eventName: User Login", "eventName: event-1"),
        (
            "eventName=User Login srcuser=alice action=success",
            "eventName=event-1 srcuser=*** action=success",
        ),
        (
            'eventName="User Login" srcuser=alice',
            'eventName="event-1" srcuser=***',
        ),
        (
            "eventName='Password Reset' user=bob",
            "eventName='event-1' user=***",
        ),
    )
    for raw, expected in cases:
        assert _hunt_redact(raw) == expected, raw
    same = _hunt_redact('eventName=User Login x=1 eventName="User Login"')
    assert same == 'eventName=event-1 x=1 eventName="event-1"'
    csv = _hunt_redact(
        "eventName,action\nUser Login,success\nPassword Reset,failure\n"
    )
    assert "User Login" not in csv
    assert "Password Reset" not in csv
    assert "event-1" in csv and "event-2" in csv


def test_redact_text_preserves_colon_fields_after_colon_event_name() -> None:
    assert _hunt_redact(
        "eventName: Brute Force Attempt srcuser: alice action: success"
    ) == "eventName: event-1 srcuser: *** action: success"
    assert _hunt_redact("eventName: User Login action: success") == (
        "eventName: event-1 action: success"
    )
    assert _hunt_redact(
        "eventName: User Login action: success srcuser: alice"
    ) == "eventName: event-1 action: success srcuser: ***"
    assert _hunt_redact(
        "eventName: User Login srcuser=alice action=success"
    ) == "eventName: event-1 srcuser=*** action=success"
    assert _hunt_redact("eventName: Login 10:00:00 action: success") == (
        "eventName: event-1 action: success"
    )
    assert _hunt_redact("eventName: Login 2001:db8::1 action: success") == (
        "eventName: event-1 action: success"
    )
    assert _hunt_redact("eventName: Login http://example.test/x action: success") == (
        "eventName: event-1 action: success"
    )


def test_redact_text_does_not_over_redact_file_names_prose_or_cpp_tokens() -> None:
    raw = "report.pdf for authentication std::vector"
    assert _hunt_redact(raw) == raw


def test_redact_text_keeps_json_and_quoted_kv_valid_when_message_mentions_event_name() -> None:
    from app.modules.customers.log_parsers import parse_log

    raw_json = '{"message": "saw eventName=User Login today", "user": "alice"}'
    out = _hunt_redact(raw_json)
    parsed = json.loads(out)
    assert parsed["message"] == "saw eventName=User Login today"
    assert parsed["user"] == "***"
    assert "alice" not in out

    raw_json2 = '{"eventName": "User Login", "message": "eventName=Other"}'
    out2 = _hunt_redact(raw_json2)
    parsed2 = json.loads(out2)
    assert parsed2["eventName"] == "event-1"
    assert parsed2["message"] == "eventName=Other"

    raw_ndjson = (
        '{"eventName": "User Login", "message": "saw eventName=Other today", '
        '"user": "alice"}\n'
        '{"eventName": "Password Reset", "message": "ok", "user": "bob"}\n'
    )
    out_nd = _hunt_redact(raw_ndjson)
    rows = [json.loads(line) for line in out_nd.splitlines() if line.strip()]
    assert rows[0]["eventName"] == "event-2"
    assert rows[0]["message"] == "saw eventName=Other today"
    assert rows[0]["user"] == "***"
    assert rows[1]["eventName"] == "event-1"
    for raw_value in ("alice", "bob", "User Login", "Password Reset"):
        assert raw_value not in out_nd

    raw_kv = 'message="saw eventName=User Login today" srcuser=alice action=success'
    out_kv = _hunt_redact(raw_kv)
    assert out_kv == 'message="saw eventName=User Login today" srcuser=*** action=success'
    assert "message" in parse_log(out_kv).field_names()


def test_redact_text_masks_free_text_domains_without_whitelist_and_keeps_files() -> None:
    domains = (
        "web.company.ge",
        "api.security",
        "host.solutions",
        "box.network",
        "mail.company",
        "dc.office",
        "x.pro",
        "y.cc",
        "z.name",
        "host.mobi",
        "server.corp.company",
    )
    for domain in domains:
        out = _hunt_redact(f"visited {domain} today")
        assert out == "visited *** today", domain
    for filename in (
        "report.pdf",
        "README.md",
        "notes.txt",
        "access.log",
        "data.json",
        "archive.zip",
        "image.png",
    ):
        assert _hunt_redact(f"attached {filename}") == f"attached {filename}", filename


def test_redact_text_masks_usernames_before_colon_paren_and_equals() -> None:
    cases = (
        ("user alice: logged in", "user ***: logged in"),
        ("login for alice: ok", "login for ***: ok"),
        ("Failed password for alice: bad", "Failed password for ***: bad"),
        ("user (alice)", "user (***)"),
        ("for invalid alice", "for invalid ***"),
    )
    for raw, expected in cases:
        assert _hunt_redact(raw) == expected, raw
    equals = _hunt_redact("user alice=admin")
    assert "alice" not in equals
    assert equals == "user ***=***"
    assert _hunt_redact("user id 123 by services") == "user id 123 by services"


def test_redact_text_preserves_json_for_non_string_event_name_values() -> None:
    cases = (
        ('{"eventName": null, "user": "alice"}', {"eventName": None, "user": "***"}),
        (
            '{"eventName": 12345, "user": "alice"}',
            {"eventName": 12345, "user": "***"},
        ),
        (
            '{"qidname": 4625, "srcip": "10.0.0.1"}',
            {"qidname": 4625, "srcip": "***"},
        ),
        ('{"eventName": true}', {"eventName": True}),
        ('{"eventName": [], "user": "alice"}', {"eventName": [], "user": "***"}),
        ('{"eventName": {}, "user": "alice"}', {"eventName": {}, "user": "***"}),
        (
            '{"eventName": ["User Login"], "user": "alice"}',
            {"eventName": ["event-1"], "user": "***"},
        ),
    )
    for raw, expected in cases:
        out = _hunt_redact(raw)
        assert json.loads(out) == expected, (raw, out)
        for canary in ("alice", "10.0.0.1", "User Login"):
            assert canary not in out, (raw, out)

    nested = '{"eventName": {"a": "User Login", "b": null, "c": 7}, "user": "alice"}'
    assert json.loads(_hunt_redact(nested)) == {
        "eventName": {"a": "event-1", "b": None, "c": 7},
        "user": "***",
    }

    ndjson = (
        '{"eventName": null, "user": "alice"}\n'
        '{"eventName": ["User Login"], "user": "bob"}\n'
    )
    out_nd = _hunt_redact(ndjson)
    rows = [json.loads(line) for line in out_nd.splitlines() if line.strip()]
    assert rows == [
        {"eventName": None, "user": "***"},
        {"eventName": ["event-1"], "user": "***"},
    ]
    assert "alice" not in out_nd and "bob" not in out_nd


def test_redact_text_p2_login_pairs_domain_collisions_and_numeric_colon_fields() -> None:
    assert _hunt_redact("login alice") == "login ***"
    assert _hunt_redact("login alice ok") == "login *** ok"
    assert _hunt_redact("login name alice") == "login name ***"
    assert _hunt_redact("login=alice action=success") == "login=*** action=success"
    assert _hunt_redact("user alice=admin") == "user ***=***"
    assert _hunt_redact("user alice/admin") == "user ***/***"
    assert _hunt_redact("login alice/admin") == "login ***/***"
    assert _hunt_redact("eventName: User Login srcport:443 action: success") == (
        "eventName: event-1 srcport:443 action: success"
    )
    assert _hunt_redact("eventName: User Login id:42 action: success") == (
        "eventName: event-1 id:42 action: success"
    )
    assert _hunt_redact("eventName: Login 10:00:00 action: success") == (
        "eventName: event-1 action: success"
    )
    for domain in ("host.md", "api.sh", "svc.so", "host.rs"):
        assert _hunt_redact(f"visited {domain} today") == "visited *** today", domain
    for filename in (
        "README.md",
        "report.pdf",
        "notes.txt",
        "access.log",
        "data.json",
        "archive.zip",
        "image.png",
        "app.py",
        "config.yaml",
    ):
        assert _hunt_redact(f"attached {filename}") == f"attached {filename}", filename
    assert _hunt_redact("README.md") == "README.md"


def test_redact_text_keeps_kv_keys_after_login_triggers_and_p2_edges() -> None:
    assert _hunt_redact("Failed login action=success srcip=10.0.0.1") == (
        "Failed login action=success srcip=***"
    )
    assert _hunt_redact("login action=success") == "login action=success"
    assert _hunt_redact("login status=failed") == "login status=failed"
    assert _hunt_redact("login result=ok") == "login result=ok"
    assert _hunt_redact("login msg=hello") == "login msg=hello"
    assert _hunt_redact("login severity=high") == "login severity=high"
    assert _hunt_redact("login srcip=10.0.0.1 dstip=10.0.0.2") == (
        "login srcip=*** dstip=***"
    )
    assert _hunt_redact("someeventName=User Login action=success") == (
        "someeventName=User Login action=success"
    )
    assert _hunt_redact("message=Failed login action=success srcip=10.0.0.1") == (
        "message=Failed login action=success srcip=***"
    )
    assert _hunt_redact("login successful action=accept") == (
        "login successful action=accept"
    )
    assert _hunt_redact("user alice=admin=root") == "user ***=***=root"
    assert _hunt_redact("see report.md") == "see report.md"
    assert _hunt_redact("Report.md") == "Report.md"
    assert _hunt_redact("event:name=User Login action=success") == (
        "event:name=event-1 action=success"
    )
    assert _hunt_redact("event.name=User Login action=success") == (
        "event.name=event-1 action=success"
    )
    pretty = '{\n  "eventName": "User Login",\n  "user": "alice"\n}'
    assert json.loads(_hunt_redact(pretty)) == {
        "eventName": "event-1",
        "user": "***",
    }
    duplicate = (
        '{"eventName": "User Login", "eventName": "Password Reset", '
        '"user": "alice"}'
    )
    duplicate_out = _hunt_redact(duplicate)
    assert json.loads(duplicate_out)["user"] == "***"
    assert "User Login" not in duplicate_out
    assert "Password Reset" not in duplicate_out
    assert _hunt_redact("login alice") == "login ***"
    assert _hunt_redact("for invalid alice") == "for invalid ***"
    assert _hunt_redact("user (alice)") == "user (***)"
    assert _hunt_redact("Failed login srcuser=alice action=success") == (
        "Failed login srcuser=*** action=success"
    )
    assert _hunt_redact("user alice=admin") == "user ***=***"
    assert _hunt_redact("user alice/admin") == "user ***/***"


def test_redact_text_masks_compressed_ipv4_embedded_ipv6_with_many_hex_groups() -> None:
    samples = (
        "::1:2:192.0.2.1",
        "::1:2:3:192.0.2.1",
        "::1:2:3:4:5:192.0.2.1",
        "::ffff:0:192.0.2.128",
        "::ffff:0:0:192.0.2.128",
        "1:2::3:4:192.0.2.1",
        "1:2:3:4:5:6:192.0.2.1",
        "1:2:3:4:5::192.0.2.1",
        "2001:db8:0:0:0:0:192.0.2.33",
        "2001:db8::192.0.2.33",
        "::ffff:192.0.2.128",
    )
    for raw in samples:
        out = _hunt_redact(f"ip={raw} x=1")
        assert out == "ip=*** x=1", raw
        assert ".0.2." not in out
    assert _hunt_redact("std::vector C::foo") == "std::vector C::foo"


def test_redact_text_handles_quoted_csv_event_name_cells_and_key_boundary() -> None:
    raw = 'eventName,action\n"User, Login",success\n"Password Reset",failure\n'
    out = _hunt_redact(raw)
    assert "User, Login" not in out
    assert "Password Reset" not in out
    assert out.splitlines() == [
        "eventName,action",
        "event-2,success",
        "event-1,failure",
    ]
    assert _hunt_redact("someeventName=Foo action=success") == (
        "someeventName=Foo action=success"
    )


def test_redact_text_masks_ipv6_free_text_pii_and_event_names_only_in_hunt_profile() -> None:
    legacy = redact_text(RAW_LOG_EXTENDED)
    assert CANARY_IPV6 in legacy
    assert CANARY_FREE_USER in legacy
    assert CANARY_EVENT_NAME in legacy
    assert CANARY_EMAIL in legacy
    legacy_profile = field_onboarding.LEGACY_ONBOARDING_PROFILE
    assert legacy_profile.mask_event_names is False

    profile = field_onboarding.HUNT_ONBOARDING_PROFILE
    assert (
        profile.mask_ips,
        profile.mask_usernames,
        profile.mask_domains,
        profile.mask_uuids,
        profile.mask_event_names,
    ) == (True, True, True, True, True)
    redacted = _hunt_redact(RAW_LOG_EXTENDED)
    for canary in (*CANARY_VALUES, *EXTENDED_CANARIES):
        assert canary not in redacted, canary
    assert "***" in redacted
    assert 'eventName="event-1"' in redacted
    assert 'eventName="event-2"' in redacted


def test_group_event_names_never_expose_raw_event_names() -> None:
    from app.modules.customers.log_parsers import parse_log

    raw = json.dumps(
        [
            {"EVENT NAME": CANARY_EVENT_NAME, "srcip": CANARY_IPV6},
            {
                "eventName": "User Login",
                "message": f"login for {CANARY_FREE_USER} email {CANARY_EMAIL}",
            },
        ]
    )
    redacted = _hunt_redact(raw)
    for canary in (*CANARY_VALUES, *EXTENDED_CANARIES):
        assert canary not in redacted, canary
    draft = hunt.build_hunt_structure(
        redacted, log_source_type="QRadar Events", source_digest="d" * 64
    )
    assert list(draft.event_names) == ["event-1", "event-2"]
    for field in draft.fields:
        assert field.examples == ["***"]
    out = draft.to_out(
        upload_id=uuid.uuid4(),
        thread_id=uuid.uuid4(),
        customer_id=CUSTOMER_A,
        log_source_type="QRadar Events",
        source_digest="d" * 64,
        redaction_confirmed=True,
        status="PROPOSED",
    )
    serialized = out.model_dump_json()
    payload = hunt.structure_port_payload(out)
    for canary in (*CANARY_VALUES, *EXTENDED_CANARIES):
        assert canary not in serialized, canary
        assert canary not in payload, canary
    assert "User Login" not in serialized and "User Login" not in payload
    assert json.loads(payload)["eventNames"] == ["event-1", "event-2"]

    # Defense in depth: even an unredacted parse never exposes raw names.
    assert hunt.group_event_names(parse_log(raw)) == ["event-1", "event-2"]


def test_compare_hunt_fields_covers_type_examples_aliases_and_pii() -> None:
    base = {
        "type": "keyword",
        "examples": ["***"],
        "aliases": [],
        "pii": False,
    }
    assert hunt.compare_hunt_fields(base, dict(base)) == []
    assert hunt.compare_hunt_fields(base, {**base, "type": "text"}) == ["type"]
    assert hunt.compare_hunt_fields(base, {**base, "examples": ["changed"]}) == [
        "examples"
    ]
    assert hunt.compare_hunt_fields(base, {**base, "aliases": ["disposition"]}) == [
        "aliases"
    ]
    assert hunt.compare_hunt_fields(base, {**base, "pii": True}) == ["pii"]
    assert hunt.compare_hunt_fields(
        base, {"type": "text", "examples": ["x"], "aliases": ["a"], "pii": True}
    ) == ["type", "examples", "aliases", "pii"]


def test_migration_head_is_0047_and_m10_module_registers_additive_routes() -> None:
    path = BACKEND_DIR / "alembic" / "versions" / "0047_copilot_schema.py"
    specification = importlib.util.spec_from_file_location("m12_0047_head", path)
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    assert module.revision == "0047"
    assert module.down_revision == "0046"

    contract = create_app(build_settings()).openapi()
    prefix = "/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding"
    expected = {
        f"{prefix}/uploads": {"post"},
        f"{prefix}/uploads/{{upload_id}}/structure": {"get"},
        f"{prefix}/uploads/{{upload_id}}/redaction-confirmations": {"post"},
        f"{prefix}/uploads/{{upload_id}}/proposals": {"post"},
        f"{prefix}/suggestions/{{suggestion_id}}": {"get"},
        f"{prefix}/suggestions/{{suggestion_id}}/preview": {"get"},
        f"{prefix}/suggestions/{{suggestion_id}}/decisions": {"post"},
    }
    for route, verbs in expected.items():
        assert route in contract["paths"], route
        assert set(contract["paths"][route]) == verbs, route
    paths = list(contract["paths"])
    assert len(paths) == len(set(paths))
    assert (
        "/api/analyst/v1/customers/{customer_id}/onboarding/suggestions/"
        "{suggestion_id}/decisions" in contract["paths"]
    )


def _alembic(*arguments: str) -> None:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    result = subprocess.run(
        ["uv", "run", "alembic", *arguments],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


def _create_user(
    connection: Any, user_id: uuid.UUID, roles: Sequence[str], customer: uuid.UUID
) -> None:
    email = f"m10-{user_id.hex[-8:]}@test.local"
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name) "
            "VALUES (:id, :email, :email) ON CONFLICT (id) DO NOTHING"
        ),
        {"id": user_id, "email": email},
    )
    connection.execute(
        text("UPDATE identity.users SET email = :email WHERE id = :id"),
        {"id": user_id, "email": email},
    )
    connection.execute(
        text("DELETE FROM identity.user_roles WHERE user_id = :id"), {"id": user_id}
    )
    for role in roles:
        connection.execute(
            text(
                "INSERT INTO identity.user_roles (user_id, role_name) "
                "VALUES (:id, :role) ON CONFLICT DO NOTHING"
            ),
            {"id": user_id, "role": role},
        )
    connection.execute(
        text(
            "INSERT INTO identity.customer_access "
            "(user_id, customer_id, access_level) VALUES (:id, :customer, 'write') "
            "ON CONFLICT DO NOTHING"
        ),
        {"id": user_id, "customer": customer},
    )


MUTABLE_TABLES = (
    "onboarding.field_suggestions",
    "onboarding.uploaded_files",
    "onboarding.chat_messages",
    "onboarding.chat_threads",
    "customers.revision_approvals",
    "governance.audit_events",
    "m6.environment_declarations",
    "customers.field_catalog_entries",
    "customers.inventory_revisions",
)


def _purge(engine: Engine) -> None:
    with engine.begin() as connection:
        existing = [
            table
            for table in MUTABLE_TABLES
            if connection.execute(text(f"SELECT to_regclass('{table}')")).scalar_one()
            is not None
        ]
        for table in existing:
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        for table in existing:
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
        for table in existing:
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )


def _seed(engine: Engine) -> None:
    _purge(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M10-02 tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar'), "
                "(:b, 'M10-02 tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar')"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        _create_user(connection, PROPOSER_A, ("ANALYST", "CUSTOMER_STEWARD"), CUSTOMER_A)
        _create_user(connection, REVIEWER_A, ("REVIEWER", "CUSTOMER_STEWARD"), CUSTOMER_A)
        _create_user(connection, ANALYST_A, ("ANALYST",), CUSTOMER_A)
        _create_user(connection, REVIEWER_B, ("REVIEWER", "CUSTOMER_STEWARD"), CUSTOMER_B)


@pytest.fixture(scope="module")
def harness() -> Iterator[dict[str, Any]]:
    assert RUNTIME_URL and MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    if _version(migrator) != HEAD_REVISION:
        _alembic("upgrade", "head")
    assert _version(migrator) == HEAD_REVISION
    _seed(migrator)
    try:
        yield {"migrator": migrator, "runtime": runtime}
    finally:
        _purge(migrator)
        migrator.dispose()
        runtime.dispose()


@pytest.fixture
def clean(harness: dict[str, Any]) -> dict[str, Any]:
    _seed(harness["migrator"])
    return harness


def _session(
    engine: Engine, customer: uuid.UUID, user_id: uuid.UUID | None = None
) -> Session:
    session = Session(bind=engine)
    session.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(customer)},
    )
    if user_id is not None:
        session.execute(
            text("SELECT set_config('app.user_id', :user, true)"),
            {"user": str(user_id)},
        )
    return session


def _proposer() -> Identity:
    return _identity(PROPOSER_A, ("ANALYST", "CUSTOMER_STEWARD"), (CUSTOMER_A,))


def _reviewer() -> Identity:
    return _identity(REVIEWER_A, ("REVIEWER", "CUSTOMER_STEWARD"), (CUSTOMER_A,))


def _confirm_request(upload: HuntLogStructureOut) -> RedactionConfirmIn:
    return RedactionConfirmIn(
        reviewerId=REVIEWER_A,
        expectedSourceDigest=upload.sourceDigest,
        rationale="redaction reviewed",
    )


def _audit_payloads(engine: Engine) -> str:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT payload::text FROM governance.audit_events "
                "WHERE customer_id = :c ORDER BY occurred_at, id"
            ),
            {"c": CUSTOMER_A},
        ).scalars()
        return "\n".join(str(row) for row in rows)


def _assert_no_canaries(rendered: str, canaries: Sequence[str] = CANARY_VALUES) -> None:
    for canary in canaries:
        assert canary not in rendered, f"raw canary leaked: {canary}"


@db
def test_upload_masks_identifiers_at_rest_and_returns_masked_structure(
    clean: dict[str, Any],
) -> None:
    proposer = _proposer()
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        structure = hunt.upload_hunt_log(
            session, proposer, customer_id=CUSTOMER_A, body=_upload_body()
        )
        session.commit()

    assert structure.logSourceType == LOG_SOURCE_TYPE
    assert structure.sourceCategory == "linux-server-auth-logs"
    assert structure.product == LOG_SOURCE_TYPE
    assert structure.detectedFormat == "key_value"
    assert structure.eventNames == ["event-1", "event-2"]
    assert len(structure.sourceDigest) == 64
    assert structure.redactionConfirmed is False
    assert structure.status == "PROPOSED"
    fields = {field.name: field for field in structure.fields}
    assert set(fields) >= {"eventName", "srcip", "dstip", "srcuser", "user", "action"}
    for field in structure.fields:
        assert field.examples == ["***"]
    for pii_name in ("srcip", "dstip", "srcuser", "user", "domain", "session"):
        assert fields[pii_name].pii is True
    assert fields["action"].pii is False
    _assert_no_canaries(structure.model_dump_json())
    assert "success" not in structure.model_dump_json()

    with clean["migrator"].connect() as connection:
        payload = bytes(
            connection.execute(
                text("SELECT payload FROM onboarding.uploaded_files WHERE id = :id"),
                {"id": structure.uploadId},
            ).scalar_one()
        ).decode("utf-8")
    _assert_no_canaries(payload)
    assert "***" in payload
    assert 'eventName="event-2"' in payload
    assert "User Login" not in payload
    assert "Password Reset" not in payload
    assert "Hunter" not in payload


@db
def test_upload_redacts_ipv6_free_text_and_raw_event_names_at_rest(
    clean: dict[str, Any],
) -> None:
    proposer = _proposer()
    reviewer = _reviewer()
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        structure = hunt.upload_hunt_log(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            body=_upload_body(RAW_LOG_EXTENDED),
        )
        session.commit()
    assert structure.eventNames == ["event-1", "event-2"]
    assert all(field.examples == ["***"] for field in structure.fields)
    rendered = structure.model_dump_json()
    for canary in (*CANARY_VALUES, *EXTENDED_CANARIES):
        assert canary not in rendered, canary
    assert "User Login" not in rendered

    with clean["migrator"].connect() as connection:
        payload = bytes(
            connection.execute(
                text("SELECT payload FROM onboarding.uploaded_files WHERE id = :id"),
                {"id": structure.uploadId},
            ).scalar_one()
        ).decode("utf-8")
    for canary in (*CANARY_VALUES, *EXTENDED_CANARIES):
        assert canary not in payload, canary
    assert "User Login" not in payload
    assert 'eventName="event-1"' in payload
    assert "***" in payload

    with _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        hunt.confirm_redaction(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            upload_id=structure.uploadId,
            request=_confirm_request(structure),
        )
        session.commit()
    port = SpyPort()
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        suggestion = hunt.propose_hunt_fields(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            upload_id=structure.uploadId,
            port=port,
        )
        session.commit()
    assert len(port.calls) == 1
    sent, _ = port.calls[0]
    for canary in (*CANARY_VALUES, *EXTENDED_CANARIES):
        assert canary not in sent, canary
    assert json.loads(sent)["eventNames"] == ["event-1", "event-2"]
    assert all(field["examples"] == ["***"] for field in json.loads(sent)["fields"])
    audit = _audit_payloads(clean["migrator"])
    for canary in (*CANARY_VALUES, *EXTENDED_CANARIES):
        assert canary not in audit, canary
    suggestion_json = suggestion.model_dump_json()
    for canary in (*CANARY_VALUES, *EXTENDED_CANARIES):
        assert canary not in suggestion_json, canary


@db
def test_upload_rejects_unknown_format_as_bounded_error(clean: dict[str, Any]) -> None:
    proposer = _proposer()
    with (
        _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session,
        pytest.raises(field_onboarding.OnboardingParseError) as error,
    ):
        hunt.upload_hunt_log(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            body=_upload_body("plain prose without any fields"),
        )
    assert error.value.code in {"UNSUPPORTED_FORMAT", "EMPTY_DOCUMENT"}


@db
def test_foreign_upload_is_not_found_for_another_tenant(clean: dict[str, Any]) -> None:
    proposer = _proposer()
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        structure = hunt.upload_hunt_log(
            session, proposer, customer_id=CUSTOMER_A, body=_upload_body()
        )
        session.commit()
    outsider = _identity(REVIEWER_B, ("REVIEWER", "CUSTOMER_STEWARD"), (CUSTOMER_B,))
    with _session(clean["runtime"], CUSTOMER_B, outsider.user_id) as session:
        with pytest.raises(NotFoundError):
            hunt.get_hunt_structure(
                session, outsider, customer_id=CUSTOMER_A, upload_id=structure.uploadId
            )
        with pytest.raises(NotFoundError):
            hunt.confirm_redaction(
                session,
                outsider,
                customer_id=CUSTOMER_A,
                upload_id=structure.uploadId,
                request=RedactionConfirmIn(
                    reviewerId=REVIEWER_B, expectedSourceDigest=structure.sourceDigest
                ),
            )
        with pytest.raises(NotFoundError):
            hunt.propose_hunt_fields(
                session,
                outsider,
                customer_id=CUSTOMER_A,
                upload_id=structure.uploadId,
                port=SpyPort(),
            )


@db
def test_cleared_upload_payload_is_a_domain_error_not_a_crash(
    clean: dict[str, Any],
) -> None:
    """M15-05b P2-1: a retention-cleared hunt payload reads as a domain error."""
    proposer = _proposer()
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        structure = hunt.upload_hunt_log(
            session, proposer, customer_id=CUSTOMER_A, body=_upload_body()
        )
        session.commit()
    with clean["migrator"].begin() as connection:
        connection.execute(
            text("SELECT set_config('app.onboarding_payload_cleanup', 'true', true)")
        )
        connection.execute(
            text(
                "UPDATE onboarding.uploaded_files "
                "SET payload = NULL, payload_cleared_at = now() WHERE id = :id"
            ),
            {"id": structure.uploadId},
        )
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        with pytest.raises(AppError) as excinfo:
            hunt.get_hunt_structure(
                session, proposer, customer_id=CUSTOMER_A, upload_id=structure.uploadId
            )
        assert excinfo.value.status_code in (409, 410)
        assert excinfo.value.code == "UPLOAD_PAYLOAD_CLEARED"


@db
def test_confirmation_without_reviewer_is_denied_and_blocks_the_port(
    clean: dict[str, Any],
) -> None:
    proposer = _proposer()
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        structure = hunt.upload_hunt_log(
            session, proposer, customer_id=CUSTOMER_A, body=_upload_body()
        )
        session.commit()

    port = SpyPort()
    _assert_port_is_protocol(port)
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        with pytest.raises(hunt.RedactionNotConfirmed):
            hunt.propose_hunt_fields(
                session,
                proposer,
                customer_id=CUSTOMER_A,
                upload_id=structure.uploadId,
                port=port,
            )
        assert port.calls == []
        with pytest.raises(ForbiddenError):
            hunt.confirm_redaction(
                session,
                proposer,
                customer_id=CUSTOMER_A,
                upload_id=structure.uploadId,
                request=_confirm_request(structure),
            )
        session.rollback()

    reviewer = _reviewer()
    with _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        with pytest.raises(ForbiddenError):
            hunt.confirm_redaction(
                session,
                reviewer,
                customer_id=CUSTOMER_A,
                upload_id=structure.uploadId,
                request=RedactionConfirmIn(
                    reviewerId=uuid.uuid4(),
                    expectedSourceDigest=structure.sourceDigest,
                ),
            )
        with pytest.raises(ConflictError):
            hunt.confirm_redaction(
                session,
                reviewer,
                customer_id=CUSTOMER_A,
                upload_id=structure.uploadId,
                request=RedactionConfirmIn(
                    reviewerId=REVIEWER_A, expectedSourceDigest="0" * 64
                ),
            )
        session.rollback()

    with _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        confirmed = hunt.confirm_redaction(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            upload_id=structure.uploadId,
            request=_confirm_request(structure),
        )
        session.commit()
    assert confirmed.redactionConfirmed is True
    assert confirmed.status == "PROPOSED"
    assert confirmed.sourceDigest == structure.sourceDigest
    _assert_no_canaries(confirmed.model_dump_json())
    _assert_no_canaries(_audit_payloads(clean["migrator"]))

    with (
        _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session,
        pytest.raises(ConflictError),
    ):
        hunt.confirm_redaction(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            upload_id=structure.uploadId,
            request=_confirm_request(structure),
        )


@db
def test_propose_sends_structure_only_and_scrubs_port_examples(
    clean: dict[str, Any],
) -> None:
    proposer = _proposer()
    reviewer = _reviewer()
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        structure = hunt.upload_hunt_log(
            session, proposer, customer_id=CUSTOMER_A, body=_upload_body()
        )
        session.commit()
    with _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        hunt.confirm_redaction(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            upload_id=structure.uploadId,
            request=_confirm_request(structure),
        )
        session.commit()

    port = SpyPort(leak_examples=True)
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        suggestion = hunt.propose_hunt_fields(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            upload_id=structure.uploadId,
            port=port,
        )
        session.commit()

    assert len(port.calls) == 1
    sent, detected_format = port.calls[0]
    assert detected_format == "key_value"
    assert len(sent) <= MAX_EXCERPT
    assert len(sent) < 4000
    _assert_no_canaries(sent)
    assert "success" not in sent and "failure" not in sent
    assert "eventName=" not in sent and "srcip=" not in sent
    body = json.loads(sent)
    assert set(body) == {"sourceCategory", "product", "logSourceType", "eventNames", "fields"}
    assert all(field["examples"] == ["***"] for field in body["fields"])
    assert body["eventNames"] == ["event-1", "event-2"]

    assert isinstance(suggestion, HuntSuggestionOut)
    assert suggestion.status == "PROPOSED"
    assert suggestion.uploadId == structure.uploadId
    assert suggestion.logSourceType == LOG_SOURCE_TYPE
    assert suggestion.sourceCategory == structure.sourceCategory
    assert suggestion.product == structure.product
    for field in suggestion.fields:
        assert field.examples == ["***"]
    _assert_no_canaries(suggestion.model_dump_json())

    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        m7b_view: FieldSuggestionOut = get_suggestion(
            session, proposer, customer_id=CUSTOMER_A, suggestion_id=suggestion.id
        )
    for field in m7b_view.fields:
        assert field.examples == ["***"]
    _assert_no_canaries(m7b_view.model_dump_json())

    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        again = hunt.propose_hunt_fields(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            upload_id=structure.uploadId,
            port=port,
        )
    assert again.id == suggestion.id
    assert len(port.calls) == 1

    with clean["migrator"].connect() as connection:
        stored = str(
            connection.execute(
                text(
                    "SELECT suggestion::text FROM onboarding.field_suggestions "
                    "WHERE id = :id"
                ),
                {"id": suggestion.id},
            ).scalar_one()
        )
    _assert_no_canaries(stored)
    _assert_no_canaries(_audit_payloads(clean["migrator"]))


@db
def test_non_steward_cannot_request_a_hunt_proposal(clean: dict[str, Any]) -> None:
    proposer = _proposer()
    reviewer = _reviewer()
    analyst = _identity(ANALYST_A, ("ANALYST",), (CUSTOMER_A,))
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        structure = hunt.upload_hunt_log(
            session, proposer, customer_id=CUSTOMER_A, body=_upload_body()
        )
        session.commit()
    with _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        hunt.confirm_redaction(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            upload_id=structure.uploadId,
            request=_confirm_request(structure),
        )
        session.commit()
    port = SpyPort()
    with (
        _session(clean["runtime"], CUSTOMER_A, analyst.user_id) as session,
        pytest.raises(field_onboarding.StewardRoleRequired),
    ):
        hunt.propose_hunt_fields(
            session,
            analyst,
            customer_id=CUSTOMER_A,
            upload_id=structure.uploadId,
            port=port,
        )
    assert port.calls == []


@db
def test_preview_compares_all_attributes_and_approval_is_immutable(
    clean: dict[str, Any],
) -> None:
    proposer = _proposer()
    reviewer = _reviewer()
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        structure = hunt.upload_hunt_log(
            session, proposer, customer_id=CUSTOMER_A, body=_upload_body()
        )
        session.commit()
    with _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        hunt.confirm_redaction(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            upload_id=structure.uploadId,
            request=_confirm_request(structure),
        )
        session.commit()

    first_port = SpyPort()
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        suggestion = hunt.propose_hunt_fields(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            upload_id=structure.uploadId,
            port=first_port,
        )
        session.commit()

    with _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        preview = hunt.preview_hunt_suggestion(
            session, reviewer, customer_id=CUSTOMER_A, suggestion_id=suggestion.id
        )
    assert preview.inventoryRevisionId is None
    assert preview.entries
    by_name = {entry.field: entry for entry in preview.entries}
    assert by_name["action"].op == "added"
    assert by_name["action"].before is None
    assert by_name["action"].after["type"] == "keyword"
    assert by_name["action"].after["examples"] == ["***"]
    assert by_name["action"].after["pii"] is False

    decision = RevisionProposalRequest(
        suggestionId=suggestion.id,
        expectedRevisionId=suggestion.id,
        decision="ACCEPT",
        reviewerId=REVIEWER_A,
        rationale="hunt onboarding accepted",
    )
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        with pytest.raises(ForbiddenError):
            hunt.decide_hunt_suggestion(
                session,
                proposer,
                customer_id=CUSTOMER_A,
                suggestion_id=suggestion.id,
                request=decision,
            )
        session.rollback()
    with _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        with pytest.raises(ForbiddenError):
            hunt.decide_hunt_suggestion(
                session,
                reviewer,
                customer_id=CUSTOMER_A,
                suggestion_id=suggestion.id,
                request=decision.model_copy(update={"reviewerId": uuid.uuid4()}),
            )
        session.rollback()
    with _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        outcome = hunt.decide_hunt_suggestion(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            suggestion_id=suggestion.id,
            request=decision,
        )
        session.commit()
    assert outcome.status == "ACCEPTED"
    assert outcome.inventoryRevisionId is not None
    assert outcome.declarationRevisionId is not None
    assert outcome.inventoryDigest and len(outcome.inventoryDigest) == 64

    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        accepted = hunt.get_hunt_suggestion(
            session, proposer, customer_id=CUSTOMER_A, suggestion_id=suggestion.id
        )
        accepted_structure = hunt.get_hunt_structure(
            session, proposer, customer_id=CUSTOMER_A, upload_id=structure.uploadId
        )
    assert accepted.status == "ACCEPTED"
    assert accepted.reviewerId == REVIEWER_A
    assert accepted_structure.status == "ACCEPTED"
    assert accepted_structure.redactionConfirmed is True

    with clean["migrator"].connect() as connection:
        inventory_id = str(outcome.inventoryRevisionId)
        before_row = connection.execute(
            text("SELECT content_digest FROM customers.inventory_revisions WHERE id = :id"),
            {"id": outcome.inventoryRevisionId},
        ).one()
    with pytest.raises(DBAPIError), clean["migrator"].begin() as connection:
        connection.execute(
            text(
                "UPDATE customers.inventory_revisions "
                "SET content_digest = content_digest WHERE id = :id"
            ),
            {"id": outcome.inventoryRevisionId},
        )
    with pytest.raises(DBAPIError), clean["migrator"].begin() as connection:
        connection.execute(
            text("DELETE FROM customers.inventory_revisions WHERE id = :id"),
            {"id": outcome.inventoryRevisionId},
        )
    with clean["migrator"].connect() as connection:
        after_row = connection.execute(
            text("SELECT content_digest FROM customers.inventory_revisions WHERE id = :id"),
            {"id": inventory_id},
        ).one()
    assert tuple(before_row) == tuple(after_row)

    with (
        _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session,
        pytest.raises(ConflictError),
    ):
        hunt.decide_hunt_suggestion(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            suggestion_id=suggestion.id,
            request=RevisionProposalRequest(
                suggestionId=suggestion.id,
                expectedRevisionId=suggestion.id,
                decision="REJECT",
                reviewerId=REVIEWER_A,
            ),
        )

    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        second = hunt.upload_hunt_log(
            session, proposer, customer_id=CUSTOMER_A, body=_upload_body()
        )
        session.commit()
    with _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        hunt.confirm_redaction(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            upload_id=second.uploadId,
            request=_confirm_request(second),
        )
        session.commit()
    with _session(clean["runtime"], CUSTOMER_A, proposer.user_id) as session:
        changed = hunt.propose_hunt_fields(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            upload_id=second.uploadId,
            port=SpyPort(mutate=True),
        )
        session.commit()
    with _session(clean["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        preview_changed = hunt.preview_hunt_suggestion(
            session, reviewer, customer_id=CUSTOMER_A, suggestion_id=changed.id
        )
    assert preview_changed.inventoryRevisionId == outcome.inventoryRevisionId
    changed_by_name = {entry.field: entry for entry in preview_changed.entries}
    action_entry = changed_by_name["action"]
    assert action_entry.op == "changed"
    assert action_entry.changes == ["type", "aliases", "pii"]
    assert action_entry.before == {
        "type": "keyword",
        "examples": ["***"],
        "aliases": [],
        "pii": False,
    }
    assert action_entry.after == {
        "type": "text",
        "examples": ["***"],
        "aliases": ["disposition"],
        "pii": True,
    }
    event_name_entry = changed_by_name["eventName"]
    assert event_name_entry.op == "changed"
    assert event_name_entry.changes == ["aliases"]
    assert changed_by_name["srcip"].op == "unchanged"
    assert changed_by_name["srcip"].changes == []
    _assert_no_canaries(_audit_payloads(clean["migrator"]))


@db
def test_http_flow_rejects_missing_reviewer_and_reports_accepted_status(
    clean: dict[str, Any],
) -> None:
    port = SpyPort()
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    app.state.field_suggestion_port = port
    prefix = f"/api/analyst/v1/customers/{CUSTOMER_A}/hunting/log-onboarding"
    proposer_email = f"m10-{PROPOSER_A.hex[-8:]}@test.local"
    reviewer_email = f"m10-{REVIEWER_A.hex[-8:]}@test.local"
    proposer_headers = {"X-Dev-User": proposer_email}
    reviewer_headers = {"X-Dev-User": reviewer_email}

    with TestClient(app) as client:
        upload = client.post(
            f"{prefix}/uploads",
            json=_upload_body().model_dump(),
            headers=proposer_headers,
        )
        assert upload.status_code == 201, upload.text
        upload_json = upload.json()
        assert upload_json["eventNames"] == ["event-1", "event-2"]
        assert all(field["examples"] == ["***"] for field in upload_json["fields"])
        _assert_no_canaries(upload.text)
        upload_id = upload_json["uploadId"]
        digest = upload_json["sourceDigest"]

        missing = client.post(
            f"{prefix}/uploads/{upload_id}/redaction-confirmations",
            json={"expectedSourceDigest": digest},
            headers=reviewer_headers,
        )
        assert missing.status_code == 422, missing.text

        not_reviewer = client.post(
            f"{prefix}/uploads/{upload_id}/redaction-confirmations",
            json={"reviewerId": str(PROPOSER_A), "expectedSourceDigest": digest},
            headers=proposer_headers,
        )
        assert not_reviewer.status_code == 403, not_reviewer.text

        blocked = client.post(
            f"{prefix}/uploads/{upload_id}/proposals", headers=proposer_headers
        )
        assert blocked.status_code == 403, blocked.text
        assert port.calls == []

        confirmed = client.post(
            f"{prefix}/uploads/{upload_id}/redaction-confirmations",
            json={"reviewerId": str(REVIEWER_A), "expectedSourceDigest": digest},
            headers=reviewer_headers,
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["redactionConfirmed"] is True

        proposed = client.post(
            f"{prefix}/uploads/{upload_id}/proposals", headers=proposer_headers
        )
        assert proposed.status_code == 201, proposed.text
        proposal_json = proposed.json()
        assert proposal_json["status"] == "PROPOSED"
        assert len(port.calls) == 1
        suggestion_id = proposal_json["id"]

        preview = client.get(
            f"{prefix}/suggestions/{suggestion_id}/preview", headers=reviewer_headers
        )
        assert preview.status_code == 200, preview.text
        assert all(entry["op"] == "added" for entry in preview.json()["entries"])

        decided = client.post(
            f"{prefix}/suggestions/{suggestion_id}/decisions",
            json={
                "suggestionId": suggestion_id,
                "expectedRevisionId": suggestion_id,
                "decision": "ACCEPT",
                "reviewerId": str(REVIEWER_A),
                "rationale": "approved after preview",
            },
            headers=reviewer_headers,
        )
        assert decided.status_code == 200, decided.text
        assert decided.json()["status"] == "ACCEPTED"

        fetched = client.get(
            f"{prefix}/suggestions/{suggestion_id}", headers=reviewer_headers
        )
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["status"] == "ACCEPTED"
        _assert_no_canaries(fetched.text)

        structure = client.get(
            f"{prefix}/uploads/{upload_id}/structure", headers=reviewer_headers
        )
        assert structure.status_code == 200, structure.text
        assert structure.json()["status"] == "ACCEPTED"
        assert structure.json()["redactionConfirmed"] is True
        _assert_no_canaries(structure.text)
