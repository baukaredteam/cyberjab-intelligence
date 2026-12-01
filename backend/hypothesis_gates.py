"""M5.2 deterministic quality gates for the Hypothesis Studio domain service.

The gate engine is a pure function over plain data: it writes nothing, reads no
clock outside ``now``, opens no socket and calls no model.  It returns one result
per gate, in the fixed ``GATE_ORDER`` of docs/cyberjab/spec-m5-hypothesis-studio.md
(the order is part of the contract) and never short-circuits, so the UI can show
the full picture.

The stage selects the gate set: ``CREATE`` evaluates 1-12, ``SUBMIT`` and
``APPROVE`` evaluate 1-21.  The service layer feeds the function facts it reads
from the store (snapshot digests, current digests, duplicate existence) and turns
the verdicts into the documented refusals.  ``EGRESS_IDENTIFIER_LEAK`` is a pure
scan over the allowlisted egress payload and performs no model call.
"""
from datetime import date, datetime
import re
import unicodedata

GATE_ORDER = (
    "SCHEMA_INVALID",
    "ABLE_INCOMPLETE",
    "SMART_INCOMPLETE",
    "BASIS_UNATTRIBUTED",
    "EVIDENCE_REF_UNKNOWN",
    "EVIDENCE_DIGEST_MISMATCH",
    "CUSTOMER_SCOPE_DENIED",
    "AUTHORIZATION_MISSING",
    "PROPOSITION_DUPLICATE",
    "STALE_INPUT",
    "ORIGIN_CHANGED_STALE",
    "EGRESS_IDENTIFIER_LEAK",
    "TELEMETRY_UNEVIDENCED",
    "TELEMETRY_MISSING",
    "TELEMETRY_NO_GO",
    "CREDIBILITY_UNKNOWN",
    "PIR_NOT_ACTIVE",
    "FALSIFIABILITY_INCOMPLETE",
    "RUBRIC_BELOW_THRESHOLD",
    "RUBRIC_UNREVIEWED_AI",
    "RELEVANCE_NOT_MATCHED",
)

CREATE_GATES = GATE_ORDER[:12]
STAGE_GATES = {"CREATE": CREATE_GATES, "SUBMIT": GATE_ORDER, "APPROVE": GATE_ORDER}

PASS = "PASS"
CAVEAT = "CAVEAT"
BLOCKED = "BLOCKED"
NOT_AUTHORIZED = "NOT_AUTHORIZED"
DATA_GAP = "DATA_GAP"
NEEDS_EVIDENCE = "NEEDS_EVIDENCE"
NEEDS_REVIEW = "NEEDS_REVIEW"

RUBRIC_DIMENSIONS = ("specificity", "testability", "falsifiability", "relevance",
                     "pyramid_level_score")

INTELLIGENCE_ORIGINS = ("INTELLIGENCE_DRIVEN", "TTP_DRIVEN")
EGRESS_KIND_ORDER = ("CUSTOMER_NAME", "CONTACT", "CUSTOMER_ID", "ENVIRONMENT_VALUE",
                     "ROE")


# --------------------------------------------------------------------------- #
# small pure helpers
# --------------------------------------------------------------------------- #
def _get(obj, key, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    try:
        value = obj[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if value is None else value


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _as_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _blank(value):
    return value is None or (isinstance(value, str) and value.strip() == "")


def _norm_scores(value):
    return str(value)


def _fold(value):
    """NFKC, casefold, format characters dropped, whitespace runs collapsed."""
    text = unicodedata.normalize("NFKC", str(value))
    text = "".join(char for char in text if unicodedata.category(char) != "Cf")
    return " ".join(text.casefold().split())


LEGAL_FORMS = frozenset((
    "ооо", "ао", "тоо", "llp", "llc", "inc", "corp", "corporation", "ltd", "jsc", "pjsc",
    "gmbh", "company", "group", "holding", "холдинг", "компания"))

# Punctuation a token may carry at its edge while the word inside it is still the
# legal form: "Acme, Inc." and "(LLC)" name the same suffix as "inc" and "llc".
_TOKEN_EDGE_PUNCTUATION = ".,;:!?()[]{}\"'«»„“”‘’"

# The Cyrillic letters that read as Latin ones when a name is copied from a
# mixed-script document.  Deliberately short: the letters that show up in a
# company name, not the whole confusables range.
_HOMOGLYPHS = str.maketrans({
    "а": "a", "в": "b", "е": "e", "к": "k", "м": "m", "н": "h", "о": "o",
    "р": "p", "с": "c", "т": "t", "у": "y", "х": "x",
})

# A needle this short is only trusted as a whole word: "AB" is a name, "AB" in
# "ABc" is not.
WORD_NEEDLE_MAX = 3

_LEGAL_FORM_ALT = "|".join(sorted((re.escape(form) for form in LEGAL_FORMS),
                                 key=len, reverse=True))
_LEGAL_SEPARATOR = r"[\s,;:.\-]+"


def _dehomoglyph(text):
    """Fold the listed Cyrillic look-alikes onto their Latin reading."""
    return text.translate(_HOMOGLYPHS)


def _token_edge(token):
    return token.strip(_TOKEN_EDGE_PUNCTUATION)


def _needle_forms(kind, value):
    """``(needle, mode)`` pairs for one configured identifier.

    ``mode`` is ``substring`` (the historical comparison), ``word`` (the needle
    must stand as a whole word) or ``legal_form`` (the name is nothing but legal
    forms, so it only counts next to another legal form).
    """
    folded = _fold(value)
    if not folded:
        return []
    if kind != "CUSTOMER_NAME":
        return [(_dehomoglyph(folded), "substring")]
    return _name_needles(folded)


def _name_needles(folded):
    """Name needles, derived after the legal forms are removed from the core.

    The full folded name is compared as a substring.  The legal-form-free core
    is compared too once it is at least two characters long; a needle of
    ``WORD_NEEDLE_MAX`` characters or fewer must stand as a whole word, so
    ``AB LLC`` catches the payload ``AB`` and ``AB testing`` but not ``ABc``.
    Legal-form edges may carry punctuation ("Synthetic A, Inc."), and the
    homoglyph fold runs here, after the core is cut, so a Cyrillic legal form
    ("ООО") is still recognised as one.  A name of a single character yields no
    needle at all: a one-letter matcher would flag ordinary prose, so that name
    is documented as not protected by this scan.
    """
    tokens = [_token_edge(token) for token in folded.split(" ") if _token_edge(token)]
    while tokens and tokens[0] in LEGAL_FORMS:
        tokens.pop(0)
    while tokens and tokens[-1] in LEGAL_FORMS:
        tokens.pop()
    core = " ".join(tokens)
    pairs = []
    if not core:
        pairs.append((folded, "legal_form"))
    elif core != folded:
        pairs.append((core, "word" if len(core) <= WORD_NEEDLE_MAX else "substring"))
        pairs.append((folded, "substring"))
    else:
        pairs.append((folded, "word" if len(folded) <= WORD_NEEDLE_MAX else "substring"))
    cleaned = []
    for needle, mode in pairs:
        needle = _dehomoglyph(needle)
        if len(needle) >= 2:
            cleaned.append((needle, mode))
    return cleaned


def _needle_matches(needle, mode, values):
    if mode == "substring":
        return any(needle in value for value in values)
    escaped = re.escape(needle)
    if mode == "word":
        pattern = r"(?<!\w)" + escaped + r"(?!\w)"
    else:
        pattern = (r"(?<!\w)(?:" + escaped + _LEGAL_SEPARATOR
                   + r"(?:" + _LEGAL_FORM_ALT + r")|(?:" + _LEGAL_FORM_ALT + r")"
                   + _LEGAL_SEPARATOR + escaped + r")(?!\w)")
    return any(re.search(pattern, value) for value in values)


def scan_egress_payload(payload, identifiers):
    """Return the first ``PAYLOAD_CONTAINS_<KIND>`` detail or ``None``.

    Walks every string leaf of the allowlisted payload and matches any configured
    identifier.  Both sides are folded the same way (NFKC, casefold, format
    characters removed, whitespace collapsed) and then read through the short
    homoglyph table, so a Cyrillic letter in a copied name does not slip past.
    A customer name also matches its legal-form-free core once that core is at
    least two characters long.  Pure: no model, no socket.
    """
    needles = {}
    for kind, values in (identifiers or {}).items():
        pairs = set()
        for value in _as_list(values):
            pairs.update(_needle_forms(kind, value))
        if pairs:
            needles[kind] = sorted(pairs)

    strings = []

    def walk(node):
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, (list, tuple)):
            for value in node:
                walk(value)
        elif isinstance(node, str):
            strings.append(node)

    walk(payload)
    folded = [_dehomoglyph(_fold(value)) for value in strings]
    for kind in EGRESS_KIND_ORDER:
        for needle, mode in needles.get(kind, []):
            if _needle_matches(needle, mode, folded):
                return "PAYLOAD_CONTAINS_" + kind
    return None


def _result(gate, verdict, detail=None):
    return {"gate_code": gate, "verdict": verdict, "detail_code": detail}


# --------------------------------------------------------------------------- #
# individual gates (each returns (verdict, detail_code))
# --------------------------------------------------------------------------- #
def _gate_schema(inputs):
    detail = inputs.get("schema_error")
    if detail:
        return BLOCKED, detail
    return PASS, None


def _gate_able(revision):
    if _blank(_get(revision, "behavior")):
        return BLOCKED, "ABLE_BEHAVIOR_MISSING"
    if _blank(_get(revision, "location")):
        return BLOCKED, "ABLE_LOCATION_MISSING"
    if _blank(_get(revision, "evidence_expectation")):
        return BLOCKED, "ABLE_EVIDENCE_MISSING"
    return PASS, None


def _gate_smart(revision, environment, origin_kind):
    for field, code in (("specific", "SMART_SPECIFIC"),
                        ("measurable", "SMART_MEASURABLE"),
                        ("achievable", "SMART_ACHIEVABLE"),
                        ("relevant", "SMART_RELEVANT")):
        if _blank(_get(revision, field)):
            return BLOCKED, code
    start = _as_date(_get(revision, "time_bound_start"))
    end = _as_date(_get(revision, "time_bound_end"))
    if start is None or end is None or end <= start:
        return BLOCKED, "SMART_TIME_WINDOW_INVALID"
    retention = _get(environment, "retention_days")
    if retention is None:
        return BLOCKED, "SMART_RETENTION_UNKNOWN"
    window_days = (end - start).days + 1
    if window_days > int(retention):
        return BLOCKED, "SMART_WINDOW_EXCEEDS_RETENTION"
    if origin_kind in INTELLIGENCE_ORIGINS and not _as_list(_get(revision, "attack_techniques")):
        return BLOCKED, "SMART_ATTACK_MISSING"
    if not _as_list(_get(revision, "data_components")):
        return BLOCKED, "SMART_DATA_COMPONENT_MISSING"
    return PASS, None


def _gate_basis(revision, refs, context):
    origin_kind = _get(revision, "origin_kind") or _get(refs, "origin_kind")
    claim_ids = _as_list(_get(revision, "claim_ids"))
    techniques = _as_list(_get(revision, "attack_techniques"))
    if origin_kind == "TTP_DRIVEN":
        if techniques:
            return PASS, None
        return BLOCKED, "BASIS_NO_CLAIM_NO_TTP"
    if origin_kind == "INTELLIGENCE_DRIVEN":
        if claim_ids:
            return PASS, None
        return BLOCKED, "BASIS_NO_CLAIM_NO_TTP"
    # RISK_DRIVEN
    has_risk = bool(_get(context, "risk_reference")) or bool(_get(context, "pir_active")) \
        or bool(_get(context, "inventory_revision_id"))
    if claim_ids or has_risk:
        return PASS, None
    return BLOCKED, "BASIS_NO_REFERENCE"


def _gate_reference_integrity(revision, refs):
    claims = set(_as_list(_get(revision, "claim_ids")))
    evidence = {_get(item, "claim_id"): item for item in _as_list(_get(refs, "evidence"))}
    for claim in claims:
        item = evidence.get(claim)
        if item is None or not _get(item, "snapshot_present", False):
            return BLOCKED, "REF_CLAIM_UNKNOWN"
    for item in _as_list(_get(refs, "evidence")):
        if _get(item, "assessment_ref") and not _get(item, "assessment_present", False):
            return BLOCKED, "REF_ASSESSMENT_UNKNOWN"
    context = _get(refs, "context") or {}
    if _get(context, "pir_revision_id") is not None and not _get(context, "pir_known", True):
        return BLOCKED, "REF_PIR_UNKNOWN"
    if _get(context, "inventory_revision_id") is not None and not _get(context, "inventory_known",
                                                                       True):
        return BLOCKED, "REF_INVENTORY_UNKNOWN"
    if _get(context, "environment_revision_id") is not None and not _get(
            context, "environment_known", True):
        return BLOCKED, "REF_ENVIRONMENT_UNKNOWN"
    return PASS, None


def _gate_digest(revision, refs):
    for item in _as_list(_get(refs, "evidence")):
        current = _get(item, "current_digest")
        stored = _get(item, "item_digest")
        if current is not None and stored is not None and current != stored:
            return BLOCKED, "DIGEST_CLAIM_MISMATCH"
    bundle_current = _get(refs, "bundle_digest_current")
    if bundle_current is not None and bundle_current != _get(revision, "basis_bundle_digest"):
        return BLOCKED, "DIGEST_BUNDLE_MISMATCH"
    # The TTP basis digest is derived from the immutable revision row and is part
    # of the revision digest, so there is no independent current value to compare.
    return PASS, None


def _gate_customer_scope(refs, hypothesis_customer, granted):
    if not granted:
        return BLOCKED, "CUSTOMER_NOT_GRANTED"
    for item in _as_list(_get(refs, "evidence")):
        owner = _get(item, "customer_id")
        if owner is not None and owner != hypothesis_customer:
            return BLOCKED, "CUSTOMER_MISMATCH"
    context = _get(refs, "context") or {}
    owner = _get(context, "customer_id")
    if owner is not None and owner != hypothesis_customer:
        return BLOCKED, "CUSTOMER_MISMATCH"
    return PASS, None


def _gate_authorization(authorization, now):
    if authorization is None:
        return NOT_AUTHORIZED, "AUTH_RECORD_MISSING"
    today = _as_date(now)
    valid_from = _as_date(_get(authorization, "valid_from"))
    valid_until = _as_date(_get(authorization, "valid_until"))
    status = _get(authorization, "status")
    if status == "EXPIRED" or (today and valid_until and today > valid_until):
        return NOT_AUTHORIZED, "AUTH_EXPIRED"
    if status != "AUTHORIZED":
        return NOT_AUTHORIZED, "AUTH_STATUS_NOT_AUTHORIZED"
    if today and valid_from and today < valid_from:
        return NOT_AUTHORIZED, "AUTH_STATUS_NOT_AUTHORIZED"
    actions = _as_list(_get(authorization, "allowed_actions"))
    if "query" not in actions:
        return NOT_AUTHORIZED, "AUTH_ACTION_NOT_ALLOWED"
    return PASS, None


def _gate_duplicate(refs):
    if _get(refs, "duplicate_open", False):
        return BLOCKED, "DUPLICATE_OPEN"
    return PASS, None


def _gate_stale(refs):
    components = _as_list(_get(refs, "stale_components"))
    for name in ("BUNDLE", "EGRESS_PAYLOAD", "LOCAL_CONTEXT"):
        if name in components:
            return BLOCKED, "STALE_" + name
    return PASS, None


def _gate_origin_changed(refs):
    evidence = _as_list(_get(refs, "evidence"))
    changed = any(_get(item, "origin_changed") is True for item in evidence)
    if changed:
        return BLOCKED, "ORIGIN_CHANGED"
    missing = any(_get(item, "assessment_present") is False for item in evidence)
    if missing:
        return NEEDS_EVIDENCE, "ORIGIN_ASSESSMENT_MISSING"
    return PASS, None


def _gate_egress(refs, inputs):
    mode = inputs.get("egress_mode", "mock")
    if mode != "llm":
        return PASS, None
    detail = scan_egress_payload(inputs.get("egress_payload") or {},
                                 inputs.get("egress_identifiers") or {})
    if detail:
        return BLOCKED, detail
    return PASS, None


_SCORE_KEYS = ("visibility", "device_completeness", "field_completeness", "timeliness",
               "parsing_consistency", "retention")


def _scores_unknown(row):
    return any(_norm_scores(_get(row, key)) == "UNKNOWN" for key in _SCORE_KEYS)


def _gate_telemetry_unevidenced(telemetry):
    """Every non-UNKNOWN score needs an inventory revision and an evidence reference."""
    for row in telemetry:
        if not any(_norm_scores(_get(row, key)) != "UNKNOWN" for key in _SCORE_KEYS):
            continue
        if _blank(_get(row, "inventory_revision_id")) or _blank(_get(row, "evidence_ref")):
            return BLOCKED, "TELEMETRY_SCORE_WITHOUT_EVIDENCE"
    return PASS, None


def _gate_telemetry_missing(revision, telemetry):
    by_component = {}
    for row in telemetry:
        by_component.setdefault(_get(row, "data_component"), []).append(row)
    for component in _as_list(_get(revision, "data_components")):
        rows = by_component.get(component)
        if not rows:
            return DATA_GAP, "TELEMETRY_COMPONENT_MISSING"
        if any(_scores_unknown(row) for row in rows):
            return DATA_GAP, "TELEMETRY_COMPONENT_UNKNOWN"
    return PASS, None


def _gate_telemetry_no_go(revision, telemetry):
    """Only a required component (one named by the revision) can be a no-go."""
    required = set(_as_list(_get(revision, "data_components")))
    for row in telemetry:
        if _get(row, "data_component") not in required:
            continue
        if _norm_scores(_get(row, "visibility")) == "0":
            return DATA_GAP, "TELEMETRY_VISIBILITY_ZERO"
    return PASS, None


def _rating(item):
    reliability = str(_get(item, "source_reliability") or "").strip().upper()
    credibility = str(_get(item, "information_credibility") or "").strip()
    return reliability, credibility


def _gate_credibility(refs):
    evidence = _as_list(_get(refs, "evidence"))
    contradicted = any(_get(item, "contradicted") is True for item in evidence)
    if contradicted:
        return CAVEAT, "CREDIBILITY_CONTRADICTED"
    if any(_rating(item) == ("F", "6") for item in evidence):
        return CAVEAT, "CREDIBILITY_F6"
    unrated = any(_blank(_get(item, "source_reliability"))
                  or _blank(_get(item, "information_credibility")) for item in evidence)
    if unrated:
        return CAVEAT, "CREDIBILITY_UNRATED"
    return PASS, None


def _gate_pir(refs, revision):
    context = _get(refs, "context") or {}
    active = bool(_get(context, "pir_active", False))
    if active:
        return PASS, None
    if _get(context, "risk_reference"):
        return CAVEAT, "PIR_INACTIVE_RISK_BASIS"
    return NEEDS_EVIDENCE, "PIR_INACTIVE"


def _gate_falsifiability(revision):
    if _blank(_get(revision, "expected_observation")):
        return NEEDS_EVIDENCE, "FALSIFIABILITY_MISSING_OBSERVATION"
    if not _as_list(_get(revision, "weakening_conditions")):
        return NEEDS_EVIDENCE, "FALSIFIABILITY_MISSING_WEAKENING"
    if not _as_list(_get(revision, "contradiction_conditions")):
        return NEEDS_EVIDENCE, "FALSIFIABILITY_MISSING_CONTRADICTION"
    return PASS, None


def _gate_rubric_below(rubric):
    if rubric is None:
        return NEEDS_REVIEW, "RUBRIC_MISSING"
    total = _get(rubric, "total_score")
    threshold_total = _get(rubric, "threshold_total", 10)
    threshold_min = _get(rubric, "threshold_min", 2)
    if total is None or int(total) < int(threshold_total):
        return NEEDS_REVIEW, "RUBRIC_TOTAL"
    for dimension in RUBRIC_DIMENSIONS:
        value = _get(rubric, dimension)
        if value is None or int(value) < int(threshold_min):
            return NEEDS_REVIEW, "RUBRIC_DIMENSION_" + dimension.upper()
    return PASS, None


def _gate_rubric_ai(rubric):
    if rubric is not None and _get(rubric, "assessor_kind") == "AI":
        return NEEDS_REVIEW, "RUBRIC_AI_UNREVIEWED"
    return PASS, None


def _gate_relevance(context_ref):
    overall = _get(context_ref, "assessment_overall")
    applicability = _get(context_ref, "applicability")
    if overall == "NOT_MATCHED" or applicability == "NOT_MATCHED":
        return CAVEAT, "RELEVANCE_NOT_MATCHED"
    if overall in (None, "UNKNOWN") or applicability in (None, "UNKNOWN"):
        return CAVEAT, "RELEVANCE_UNKNOWN"
    return PASS, None


# The spec's transition table refuses SUBMIT/APPROVE on these verdicts; CAVEAT
# alone never refuses a transition (APPROVE additionally requires an
# acknowledgement per CAVEAT and a resolution per NEEDS_REVIEW).
_BLOCKING_VERDICTS = frozenset((BLOCKED, NOT_AUTHORIZED, DATA_GAP, NEEDS_EVIDENCE,
                                NEEDS_REVIEW))


def is_blocking(result):
    """True when a gate result refuses SUBMIT/APPROVE (409)."""
    return result["verdict"] in _BLOCKING_VERDICTS


def evaluate_gates(hypothesis, revision, refs, context_ref, rubric, telemetry,
                   authorization, environment, snapshot, now, *, stage="SUBMIT",
                   granted=True, egress=None):
    """Evaluate the deterministic gates for one stage.

    ``refs`` carries the facts the service read: ``evidence`` (claim references
    with their snapshot/current digests and assessment flags), ``context`` (PIR,
    inventory, environment references plus ``pir_active``/``risk_reference``),
    ``duplicate_open`` and ``stale_components``.  ``egress`` carries
    ``{"mode": .., "payload": .., "identifiers": ..}`` for the leak gate.

    Returns a list of ``{gate_code, verdict, detail_code}`` in ``GATE_ORDER`` for
    the stage's gate set, never short-circuiting.
    """
    values = dict(refs or {})
    egress = egress or {}
    context = values.get("context") or {}
    inputs = {
        "schema_error": values.get("schema_error"),
        "egress_mode": egress.get("mode", "mock"),
        "egress_payload": egress.get("payload") or {},
        "egress_identifiers": egress.get("identifiers") or {},
    }
    customer = _get(hypothesis, "customer_id")
    evidence = _as_list(values.get("evidence"))

    checks = {
        "SCHEMA_INVALID": lambda: _gate_schema(inputs),
        "ABLE_INCOMPLETE": lambda: _gate_able(revision),
        "SMART_INCOMPLETE": lambda: _gate_smart(revision, environment,
                                                _get(hypothesis, "origin_kind")),
        "BASIS_UNATTRIBUTED": lambda: _gate_basis(revision, values, context),
        "EVIDENCE_REF_UNKNOWN": lambda: _gate_reference_integrity(revision, values),
        "EVIDENCE_DIGEST_MISMATCH": lambda: _gate_digest(revision, values),
        "CUSTOMER_SCOPE_DENIED": lambda: _gate_customer_scope(values, customer, granted),
        "AUTHORIZATION_MISSING": lambda: _gate_authorization(authorization, now),
        "PROPOSITION_DUPLICATE": lambda: _gate_duplicate(values),
        "STALE_INPUT": lambda: _gate_stale(values),
        "ORIGIN_CHANGED_STALE": lambda: _gate_origin_changed(values),
        "EGRESS_IDENTIFIER_LEAK": lambda: _gate_egress(values, inputs),
        "TELEMETRY_UNEVIDENCED": lambda: _gate_telemetry_unevidenced(telemetry or []),
        "TELEMETRY_MISSING": lambda: _gate_telemetry_missing(revision, telemetry or []),
        "TELEMETRY_NO_GO": lambda: _gate_telemetry_no_go(revision, telemetry or []),
        "CREDIBILITY_UNKNOWN": lambda: _gate_credibility(values),
        "PIR_NOT_ACTIVE": lambda: _gate_pir(values, revision),
        "FALSIFIABILITY_INCOMPLETE": lambda: _gate_falsifiability(revision),
        "RUBRIC_BELOW_THRESHOLD": lambda: _gate_rubric_below(rubric),
        "RUBRIC_UNREVIEWED_AI": lambda: _gate_rubric_ai(rubric),
        "RELEVANCE_NOT_MATCHED": lambda: _gate_relevance(context_ref),
    }

    results = []
    for gate in STAGE_GATES.get(stage, GATE_ORDER):
        verdict, detail = checks[gate]()
        results.append(_result(gate, verdict, detail))
    return results
