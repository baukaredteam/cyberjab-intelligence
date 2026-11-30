"""Real workforce sessions over the M2 HTTP boundary in a disposable harness.

Auth route functions are compiled unchanged from main.py, as in the M1 HTTP test.
No provider, QRadar or AI call is attempted; non-loopback sockets are refused.
"""
import ast
import contextlib
from datetime import datetime, timezone
import io
import json
import logging
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4


FIXED_NOW = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)


def app_for(registry, context):
    from typing import Any, Dict
    from fastapi import Depends, FastAPI, HTTPException, Request, Response
    from pydantic import BaseModel
    import auth_service
    import deployment_config
    import login_throttle
    from workforce_auth import get_current_user
    from customer_registry_routes import build_router as build_registry_router, registry_response_policy
    from customer_context_routes import build_router as build_context_router
    namespace = dict(Any=Any, Dict=Dict, Depends=Depends, HTTPException=HTTPException,
                     Request=Request, Response=Response, BaseModel=BaseModel, os=os,
                     auth_service=auth_service, deployment_config=deployment_config,
                     login_throttle=login_throttle, get_current_user=get_current_user,
                     logger=logging.getLogger("fixture.auth"))
    tree = ast.parse(Path("main.py").read_text(encoding="utf-8"))
    helpers = {"LoginRequest", "_enforce_server_mode_auth", "_request_is_https", "_cookie_secure"}
    assignments = {"_SERVER_MODE_PUBLIC_PATHS", "_SERVER_MODE_PUBLIC_PREFIXES"}
    selected = [node for node in tree.body if getattr(node, "name", "") in helpers or
                isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in assignments for t in node.targets)]
    exec(compile(ast.Module(body=selected, type_ignores=[]), "main.py auth helpers", "exec"), namespace)
    app = FastAPI(dependencies=[Depends(namespace["_enforce_server_mode_auth"])])
    namespace["app"] = app
    routes = [node for node in tree.body if getattr(node, "name", "") in {"auth_login", "auth_logout", "auth_me"}]
    exec(compile(ast.Module(body=routes, type_ignores=[]), "main.py auth routes", "exec"), namespace)
    app.middleware("http")(registry_response_policy)
    app.include_router(build_registry_router(get_current_user, registry))
    app.include_router(build_context_router(get_current_user, context))
    return app


def scenario(reopen=False):
    from unittest.mock import patch
    import auth_service as auth
    from fastapi.testclient import TestClient
    from customer_registry import CustomerRegistry
    from customer_context import CustomerContext
    from shared_intel import SharedIntel

    path = Path("customer_private/registry.db")
    registry = CustomerRegistry(path, auth.get_user_by_id)
    intel = SharedIntel(Path("customer_private/intel.db"), fixture_dir=Path("test_data/threadlinqs"),
                        now=lambda: FIXED_NOW, sleeper=lambda seconds: None)
    if not reopen:
        intel.import_run("admin", "FIXTURE", {"fixture": "threat-minimal"}, request_id="cti31-seed")
        intel.import_run("admin", "FIXTURE", {"fixture": "threat-locked"}, request_id="cti31-seed-locked")
        evidence_id = next(
            item["id"] for item in intel.list_evidence("admin", "THREAT", None, 100, 0)["items"]
            if item["external_id"] == "TL-2026-0001")
        tombstoned_evidence_id = next(
            item["id"] for item in intel.list_evidence("admin", "THREAT", None, 100, 0)["items"]
            if item["external_id"] == "TL-2026-0003")
        intel.tombstone("admin", tombstoned_evidence_id, request_id="cti31-seed-tombstone")
    context = CustomerContext(Path("customer_private/context.db"), auth.get_user_by_id, registry.open,
                              now=lambda: FIXED_NOW, grant_lookup=registry.administration,
                              evidence_lookup=intel.evidence_provenance)
    password = os.environ["CTI24_FIXTURE_PASSWORD"]
    original_connect = socket.socket.connect

    def local_only(sock, address):
        if isinstance(address, tuple) and address[0].startswith("127."):
            return original_connect(sock, address)
        raise AssertionError("External sockets forbidden")

    def login(client, name):
        response = client.post("/api/auth/login", json={"username": name, "password": password})
        assert response.status_code == 200, response.text
        token = response.json()["token"]
        client.cookies.clear()
        return {"Authorization": "Bearer " + token}

    with patch("socket.socket.connect", new=local_only), \
         patch("socket.getaddrinfo", side_effect=AssertionError("External DNS forbidden")), \
         TestClient(app_for(registry, context)) as client:
        if reopen:
            state = json.loads(Path("scenario.json").read_text())
            alpha = login(client, "alpha")
            inventory = client.get("/api/mssp/customers/" + state["customer"] + "/inventory", headers=alpha)
            assert inventory.status_code == 200, inventory.text
            assert inventory.json()["state"] == "VERIFIED"
            assert inventory.json()["verified_revision_id"] == state["revision"]
            revision = client.get("/api/mssp/customers/" + state["customer"] +
                                  "/inventory/revisions/" + state["revision"], headers=alpha)
            assert revision.status_code == 200
            assert revision.json()["content_hash"] == state["hash"]
            pir = client.get("/api/mssp/customers/%s/pirs/%s" % (state["customer"], state["pir"]),
                             headers=alpha)
            assert pir.status_code == 200, pir.text
            assert pir.json()["status"] == "RETIRED"
            assert pir.json()["active_revision_id"] == state["pir_active_revision"]
            history = client.get("/api/mssp/customers/%s/pirs/%s/revisions"
                                 % (state["customer"], state["pir"]), headers=alpha)
            assert history.status_code == 200 and history.json()["total"] == 2
            assessments = client.get("/api/mssp/customers/%s/pirs/%s/relevance"
                                     % (state["customer"], state["pir"]), headers=alpha)
            assert assessments.status_code == 200, assessments.text
            assert assessments.json()["total"] == state["relevance_total"]
            assert assessments.json()["items"][0]["id"] == state["relevance_first_id"]
            assert assessments.json()["items"][0]["inventory_revision_state"] == "VERIFIED"
            admin = login(client, "admin")
            audit = client.get("/api/mssp/admin/context-audit?limit=100", headers=admin).json()
            assert audit["total"] >= state["audit_total"] > 0
            assert audit["items"][0]["id"] == state["audit_first_id"]
            assert audit["items"][0]["sequence"] == state["audit_first_sequence"]
            print("Fresh-process reopen of context.db: PASS")
            return

        for name in ["alpha", "bravo", "verifier", "unassigned"]:
            auth.create_user(name, password)
        ids = {name: auth.get_user_by_username(name)["id"]
               for name in ["admin", "alpha", "bravo", "verifier", "unassigned"]}
        admin = login(client, "admin")
        alpha = login(client, "alpha")
        bravo = login(client, "bravo")
        verifier = login(client, "verifier")
        unassigned = login(client, "unassigned")

        assert client.get("/api/mssp/qradar/instances").status_code == 401
        for user in ["alpha", "bravo"]:
            assert client.put("/api/mssp/admin/create-permissions/" + ids[user], headers=admin,
                              json={"enabled": True}).status_code == 200
        a = client.post("/api/mssp/customers", headers=alpha, json={"display_name": "Synthetic A"}).json()["id"]
        b = client.post("/api/mssp/customers", headers=bravo, json={"display_name": "Synthetic B"}).json()["id"]
        assert client.put("/api/mssp/admin/customers/%s/grants/%s" % (a, ids["verifier"]),
                          headers=admin).status_code == 200

        for user, capability in [("alpha", "INVENTORY_MANAGE"), ("alpha", "INVENTORY_VERIFY"),
                                 ("verifier", "INVENTORY_VERIFY"), ("alpha", "PIR_MANAGE"),
                                 ("alpha", "PIR_APPROVE"), ("verifier", "PIR_APPROVE")]:
            provisioned = client.put("/api/mssp/admin/context-permissions/%s/%s" % (ids[user], capability),
                                     headers=admin, json={"enabled": True})
            assert provisioned.status_code == 200, provisioned.text
        self_capability = client.put("/api/mssp/admin/context-permissions/%s/INVENTORY_MANAGE" % ids["admin"],
                                     headers=admin, json={"enabled": True})
        assert self_capability.status_code == 403
        assert client.put("/api/mssp/admin/context-permissions/%s/NOT_A_CAPABILITY" % ids["bravo"],
                          headers=admin, json={"enabled": True}).status_code == 422
        assert client.put("/api/mssp/admin/context-permissions/%s/INVENTORY_MANAGE" % ids["bravo"],
                          headers=admin, json={"enabled": True, "reason": "extra"}).status_code == 422
        assert client.get("/api/mssp/admin/context-permissions", headers=alpha).status_code == 403
        matrix = client.get("/api/mssp/admin/context-permissions", headers=admin).json()
        assert {"user_id": ids["alpha"], "capability": "INVENTORY_MANAGE", "enabled": True} in matrix["items"]

        denied_instance = client.post("/api/mssp/qradar/instances", headers=alpha,
                                      json={"display_name": "Synthetic Console 1", "deployment_label": "EU managed console"})
        assert denied_instance.status_code == 403
        assert denied_instance.json() == {"detail": "Administrator role required"}
        assert client.post("/api/mssp/qradar/instances", headers=admin,
                           json={"display_name": "Synthetic Console 1", "deployment_label": "EU managed console",
                                 "token": "must-not-be-accepted"}).status_code == 422
        one = client.post("/api/mssp/qradar/instances", headers=admin,
                          json={"display_name": "Synthetic Console 1", "deployment_label": "EU managed console",
                                "console_version": "7.5"})
        two = client.post("/api/mssp/qradar/instances", headers=admin,
                          json={"display_name": "Synthetic Console 2", "deployment_label": "retired lab"})
        assert (one.status_code, two.status_code) == (201, 201), one.text + two.text
        one, two = one.json()["id"], two.json()["id"]
        assert client.post("/api/mssp/qradar/instances", headers=admin,
                           json={"display_name": "Synthetic Console 1", "deployment_label": "duplicate"}).status_code == 409
        assert client.put("/api/mssp/qradar/instances/not-a-uuid", headers=admin,
                          json={"status": "RETIRED"}).status_code == 404
        domain = client.post("/api/mssp/qradar/instances/%s/domains" % one, headers=admin,
                             json={"name": "Events", "description": "primary", "retention_days": 30}).json()["id"]
        other_domain = client.post("/api/mssp/qradar/instances/%s/domains" % two, headers=admin,
                                   json={"name": "Events"}).json()["id"]
        log_source = client.post("/api/mssp/qradar/instances/%s/log-sources" % one, headers=admin,
                                 json={"name": "Windows Security", "dsm_name": "Microsoft Windows Security Event Log",
                                       "dsm_version": "7.5", "vendor": "Microsoft", "product": "Windows"}).json()["id"]
        other_log_source = client.post("/api/mssp/qradar/instances/%s/log-sources" % two, headers=admin,
                                       json={"name": "Linux Audit", "dsm_name": "Linux Audit"}).json()["id"]
        category = client.post("/api/mssp/qradar/instances/%s/event-categories" % one, headers=admin,
                               json={"category_key": "auth", "name": "Authentication"}).json()["id"]
        client.post("/api/mssp/qradar/instances/%s/custom-properties" % one, headers=admin,
                    json={"name": "ProcessImage", "description": "analyst note"})
        listed = client.get("/api/mssp/qradar/instances", headers=alpha)
        assert listed.status_code == 200
        assert listed.headers["cache-control"] == "no-store"
        assert {item["id"] for item in listed.json()["items"]} == {one, two}
        assert listed.json()["items"][0]["domains"] or listed.json()["items"][1]["domains"]

        payload = {
            "source_note": "manual console walkthrough, synthetic fixture",
            "bindings": [{"instance_id": one, "domain_id": domain}],
            "log_sources": [{"log_source_type_id": log_source}],
            "event_categories": [{"event_category_id": category}],
            "field_mappings": [
                {"instance_id": one, "concept": "process_name", "qradar_field": "ProcessImage",
                 "field_kind": "CUSTOM_PROPERTY"},
                {"instance_id": one, "concept": "user_name", "qradar_field": "UserName",
                 "field_kind": "EVENT_FIELD"},
            ],
            "telemetry": [
                {"instance_id": one, "domain_id": domain, "log_source_type_id": log_source,
                 "event_category_id": category, "state": "PARTIAL", "retention_days": 30,
                 "observed_from": "2026-09-01", "observed_to": "2026-11-20",
                 "note": "process creation only; no command line on this DSM"},
            ],
        }
        no_capability = client.post("/api/mssp/customers/%s/inventory/revisions" % b, headers=bravo, json=payload)
        assert no_capability.status_code == 403
        assert no_capability.json() == {"detail": "Context capability required"}
        extra_key = dict(payload, unknown="value")
        assert client.post("/api/mssp/customers/%s/inventory/revisions" % a, headers=alpha,
                           json=extra_key).status_code == 422
        created = client.post("/api/mssp/customers/%s/inventory/revisions" % a,
                              headers={**alpha, "X-Request-ID": "cti24-http-create"}, json=payload)
        assert created.status_code == 201, created.text
        assert created.headers["x-request-id"] == "cti24-http-create"
        assert created.headers["cache-control"] == "no-store"
        revision = created.json()["id"]
        assert created.json()["status"] == "DRAFT"

        self_verify = client.post("/api/mssp/customers/%s/inventory/revisions/%s/verify" % (a, revision),
                                  headers=alpha, json={"decision": "VERIFIED", "note": "self"})
        assert self_verify.status_code == 403
        assert self_verify.json() == {"detail": "Separation of duties required"}
        verify_body = {
            "decision": "VERIFIED", "note": "checked against console export",
            "verified_mappings": [{"instance_id": one, "concept": "process_name", "qradar_field": "ProcessImage"}],
            "rejected_mappings": [{"instance_id": one, "concept": "user_name", "qradar_field": "UserName",
                                   "note": "field absent on this DSM"}],
        }
        verified = client.post("/api/mssp/customers/%s/inventory/revisions/%s/verify" % (a, revision),
                               headers={**verifier, "X-Request-ID": "cti24-http-verify"}, json=verify_body)
        assert verified.status_code == 200, verified.text
        assert verified.json()["status"] == "VERIFIED"
        assert verified.json()["mapping_counts"] == {"verified": 1, "rejected": 1, "unverified": 0}
        assert client.post("/api/mssp/customers/%s/inventory/revisions/%s/verify" % (a, revision),
                           headers=verifier, json=verify_body).status_code == 409

        inventory = client.get("/api/mssp/customers/%s/inventory" % a, headers=alpha)
        assert inventory.status_code == 200
        assert inventory.json()["state"] == "VERIFIED"
        assert inventory.json()["verified_revision_id"] == revision
        assert inventory.json()["counts"] == {"bindings": 1, "log_sources": 1, "field_mappings": 2,
                                              "verified_field_mappings": 1}
        assert client.get("/api/mssp/customers/%s/inventory/revisions/%s" % (a, revision),
                          headers=alpha).json()["content_hash"]
        listing = client.get("/api/mssp/customers/%s/inventory/revisions?limit=1&offset=1" % a, headers=alpha).json()
        assert listing["total"] == 1 and listing["items"] == []

        draft_two = client.post("/api/mssp/customers/%s/inventory/revisions" % a, headers=alpha, json=payload)
        assert draft_two.status_code == 201
        with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db, db:
            db.execute("UPDATE revision_bindings SET domain_name='tampered' WHERE revision_id=?",
                       (draft_two.json()["id"],))
        mismatch = client.post("/api/mssp/customers/%s/inventory/revisions/%s/verify" % (a, draft_two.json()["id"]),
                               headers=verifier, json=verify_body)
        assert mismatch.status_code == 409, mismatch.text
        assert client.get("/api/mssp/customers/%s/inventory/revisions?limit=10" % a, headers=alpha).json()["total"] == 2

        for customer in (b, str(uuid4()), "not-a-uuid"):
            for method, suffix, body in [
                    ("GET", "/inventory", None),
                    ("POST", "/inventory/revisions", payload),
                    ("GET", "/inventory/revisions?limit=10", None),
                    ("GET", "/inventory/revisions/" + revision, None),
                    ("POST", "/inventory/revisions/" + revision + "/verify", verify_body)]:
                response = client.request(method, "/api/mssp/customers/%s%s" % (customer, suffix),
                                          headers=unassigned, json=body)
                assert response.status_code == 404, (method, customer, response.text)
                assert response.json() == {"detail": "Customer not found"}
                assert response.headers["cache-control"] == "no-store"
        for customer, headers in ((b, alpha), (a, bravo), (a, admin)):
            response = client.get("/api/mssp/customers/%s/inventory" % customer, headers=headers)
            assert response.status_code == 404
            assert response.json() == {"detail": "Customer not found"}

        assert client.put("/api/mssp/qradar/instances/%s/domains/%s" % (one, domain), headers=admin,
                          json={"status": "RETIRED"}).status_code == 200
        retired = client.post("/api/mssp/customers/%s/inventory/revisions" % a, headers=alpha, json=payload)
        assert retired.status_code == 422, retired.text

        assert client.get("/api/mssp/admin/context-audit", headers=alpha).status_code == 403
        assert client.get("/api/mssp/admin/context-audit?customer_id=not-a-uuid", headers=admin).status_code == 422
        audit = client.get("/api/mssp/admin/context-audit?customer_id=%s&limit=100" % a, headers=admin)
        assert audit.status_code == 200
        events = audit.json()
        assert events["total"] == len(events["items"]) > 0
        serialized = json.dumps(events)
        for secret in ("Synthetic A", "Synthetic Console 1", "manual console walkthrough",
                       "process creation only", "checked against console export", "analyst note"):
            assert secret not in serialized
        assert all(event["customer_id"] == a for event in events["items"])
        assert all(event["request_id"] for event in events["items"])
        assert any(event["request_id"] == "cti24-http-create" and event["decision"] == "allow" for event in events["items"])
        assert any(event["request_id"] == "cti24-http-verify" and event["decision"] == "allow" for event in events["items"])
        assert any(event["action"] == "inventory.revision.create" and event["decision"] == "deny"
                   for event in events["items"] + client.get("/api/mssp/admin/context-audit", headers=admin).json()["items"]
                   if event["customer_id"] == b)

        with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db, db:
            db.execute("CREATE TRIGGER fixture_context_audit_failure BEFORE INSERT ON context_audit "
                       "WHEN NEW.action='inventory.read' AND NEW.decision='allow' "
                       "BEGIN SELECT RAISE(ABORT,'fixture audit unavailable'); END")
        blocked = client.get("/api/mssp/customers/%s/inventory" % a, headers=alpha)
        assert blocked.status_code == 503
        assert "manual console walkthrough" not in blocked.text
        with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db, db:
            db.execute("DROP TRIGGER fixture_context_audit_failure")

        pir_body = {
            "decision": "Decide whether to fund EDR coverage for the finance segment",
            "question": "Which finance-segment hosts lack process-lineage telemetry?",
            "priority": "P1",
            "valid_from": "2026-11-01",
            "valid_until": "2027-03-01",
            "review_interval_days": 30,
            "rationale": "Budget decision due in Q1",
        }
        no_pir_capability = client.post("/api/mssp/customers/%s/pirs" % b, headers=bravo, json=pir_body)
        assert no_pir_capability.status_code == 403
        assert no_pir_capability.json() == {"detail": "Context capability required"}
        assert client.post("/api/mssp/customers/%s/pirs" % a, headers=alpha,
                           json={**pir_body, "unknown": "value"}).status_code == 422
        unknown_owner = client.post("/api/mssp/customers/%s/pirs" % a, headers=alpha,
                                    json={**pir_body, "owner_user_id": str(uuid4())})
        assert unknown_owner.status_code == 422
        assert unknown_owner.json() == {"detail": "Active workforce target required"}
        assert client.post("/api/mssp/customers/%s/pirs" % a, headers=alpha,
                           json={**pir_body, "owner_user_id": ids["verifier"]}).status_code == 403
        created_pir = client.post("/api/mssp/customers/%s/pirs" % a,
                                  headers={**alpha, "X-Request-ID": "cti25-http-pir-create"}, json=pir_body)
        assert created_pir.status_code == 201, created_pir.text
        assert created_pir.headers["cache-control"] == "no-store"
        assert created_pir.headers["x-request-id"] == "cti25-http-pir-create"
        assert created_pir.headers["location"].endswith("/pirs/" + created_pir.json()["id"])
        pir = created_pir.json()
        pir_id, first_revision = pir["id"], pir["revision"]["id"]
        assert pir["status"] == "DRAFT" and pir["active_revision_id"] is None
        assert pir["revision"]["revision"] == 1 and pir["revisions_total"] == 1

        listing = client.get("/api/mssp/customers/%s/pirs" % a, headers=alpha)
        assert listing.status_code == 200 and listing.json()["total"] == 1
        assert listing.json()["items"][0]["status"] == "DRAFT"
        assert client.get("/api/mssp/customers/%s/pirs?status=DRAFT" % a, headers=alpha).json()["total"] == 1
        assert client.get("/api/mssp/customers/%s/pirs?status=ACTIVE" % a, headers=alpha).json()["total"] == 0
        assert client.get("/api/mssp/customers/%s/pirs?status=NOPE" % a, headers=alpha).status_code == 422
        assert client.get("/api/mssp/customers/%s/pirs/%s" % (a, pir_id), headers=alpha).status_code == 200
        assert client.get("/api/mssp/customers/%s/pirs/%s" % (a, "not-a-uuid"), headers=alpha).status_code == 404

        self_approve = client.post("/api/mssp/customers/%s/pirs/%s/revisions/%s/activate"
                                   % (a, pir_id, first_revision), headers=alpha, json={})
        assert self_approve.status_code == 403, self_approve.text
        assert self_approve.json() == {"detail": "Separation of duties required"}
        assert client.post("/api/mssp/customers/%s/pirs/%s/revisions/%s/activate"
                           % (a, pir_id, first_revision), headers=verifier,
                           json={"approval_note": "ok", "unknown": "value"}).status_code == 422
        activated = client.post("/api/mssp/customers/%s/pirs/%s/revisions/%s/activate"
                                % (a, pir_id, first_revision),
                                headers={**verifier, "X-Request-ID": "cti25-http-pir-activate"},
                                json={"approval_note": "approved for Q1 planning"})
        assert activated.status_code == 200, activated.text
        assert activated.json()["active_revision_id"] == first_revision
        assert activated.json()["previous_revision_id"] is None
        assert activated.json()["status"] == "ACTIVE"
        assert activated.json()["next_review_at"] == "2026-12-26"
        assert activated.json()["review_overdue"] is False
        read_pir = client.get("/api/mssp/customers/%s/pirs/%s" % (a, pir_id), headers=alpha).json()
        assert read_pir["active_revision"]["approved_by"] == ids["verifier"]
        assert read_pir["active_revision"]["approval_note"] == "approved for Q1 planning"

        edited = client.post("/api/mssp/customers/%s/pirs/%s/revisions" % (a, pir_id), headers=alpha,
                             json={**pir_body, "decision": "Decide whether to extend EDR coverage"})
        assert edited.status_code == 201, edited.text
        assert edited.json()["status"] == "ACTIVE"
        assert edited.json()["active_revision_id"] == first_revision
        second_revision = edited.json()["revision"]["id"]
        swapped = client.post("/api/mssp/customers/%s/pirs/%s/revisions/%s/activate"
                              % (a, pir_id, second_revision), headers=verifier, json={})
        assert swapped.status_code == 200, swapped.text
        assert swapped.json()["previous_revision_id"] == first_revision
        assert swapped.json()["active_revision_id"] == second_revision
        stale = client.post("/api/mssp/customers/%s/pirs/%s/revisions/%s/activate"
                            % (a, pir_id, first_revision), headers=verifier, json={})
        assert stale.status_code == 409
        assert stale.json() == {"detail": "PIR revision is already approved"}
        history = client.get("/api/mssp/customers/%s/pirs/%s/revisions" % (a, pir_id), headers=alpha).json()
        assert history["total"] == 2 and history["items"][0]["id"] == second_revision

        scheduled = client.post("/api/mssp/customers/%s/pirs" % a, headers=alpha,
                                json={**pir_body, "decision": "Future PIR", "valid_from": "2027-01-01",
                                      "valid_until": "2027-06-01"})
        assert scheduled.status_code == 201
        scheduled_ready = client.post("/api/mssp/customers/%s/pirs/%s/revisions/%s/activate"
                                      % (a, scheduled.json()["id"], scheduled.json()["revision"]["id"]),
                                      headers=verifier, json={})
        assert scheduled_ready.status_code == 200
        assert scheduled_ready.json()["status"] == "SCHEDULED"
        assert scheduled_ready.json()["review_overdue"] is False

        retired = client.post("/api/mssp/customers/%s/pirs/%s/retire" % (a, pir_id), headers=verifier)
        assert retired.status_code == 200 and retired.json()["status"] == "RETIRED"
        assert client.get("/api/mssp/customers/%s/pirs/%s" % (a, pir_id), headers=alpha).status_code == 200
        assert client.post("/api/mssp/customers/%s/pirs/%s/revisions" % (a, pir_id), headers=alpha,
                           json={**pir_body, "decision": "Late revision"}).status_code == 409
        assert client.post("/api/mssp/customers/%s/pirs/%s/revisions/%s/activate"
                           % (a, pir_id, second_revision), headers=verifier, json={}).status_code == 409
        assert client.post("/api/mssp/customers/%s/pirs/%s/retire" % (a, pir_id),
                           headers=verifier).status_code == 409
        assert client.get("/api/mssp/customers/%s/pirs?status=RETIRED" % a, headers=alpha).json()["total"] == 1

        relevance_body = {"claim_id": str(uuid4()), "applicability": "MATCHED", "pir_alignment": "ALIGNED",
                          "telemetry_feasibility": "AVAILABLE", "rationale": "claim matches P1 scope",
                          "telemetry_scope": {"instance_id": one, "domain_id": domain,
                                              "log_source_type_id": log_source,
                                              "event_category_id": category}}
        for customer in (b, str(uuid4()), "not-a-uuid"):
            for method, suffix, body in [
                    ("GET", "/pirs", None),
                    ("POST", "/pirs", pir_body),
                    ("GET", "/pirs/" + pir_id, None),
                    ("POST", "/pirs/%s/revisions" % pir_id, pir_body),
                    ("POST", "/pirs/%s/revisions/%s/activate" % (pir_id, first_revision), {}),
                    ("POST", "/pirs/%s/retire" % pir_id, None),
                    ("GET", "/pirs/%s/revisions" % pir_id, None),
                    ("GET", "/pirs/%s/relevance" % pir_id, None),
                    ("POST", "/pirs/%s/relevance" % pir_id, relevance_body)]:
                response = client.request(method, "/api/mssp/customers/%s%s" % (customer, suffix),
                                          headers=unassigned, json=body)
                assert response.status_code == 404, (method, customer, response.text)
                assert response.json() == {"detail": "Customer not found"}
                assert response.headers["cache-control"] == "no-store"

        pir_audit = client.get("/api/mssp/admin/context-audit?customer_id=%s&limit=100" % a,
                               headers=admin)
        assert pir_audit.status_code == 200
        pir_events = pir_audit.json()["items"]
        serialized = json.dumps(pir_events)
        for secret in ("Decide whether to fund EDR coverage", "Which finance-segment hosts lack",
                       "Budget decision due in Q1", "approved for Q1 planning", "Synthetic A",
                       "manual console walkthrough"):
            assert secret not in serialized
        assert any(event["action"] == "pir.create" and event["decision"] == "allow"
                   and event["request_id"] == "cti25-http-pir-create" for event in pir_events)
        assert any(event["action"] == "pir.revision.activate" and event["decision"] == "allow"
                   and event["request_id"] == "cti25-http-pir-activate" for event in pir_events)
        assert any(event["action"] == "pir.revision.activate" and event["decision"] == "deny"
                   for event in pir_events)

        with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db, db:
            db.execute("CREATE TRIGGER fixture_pir_audit_failure BEFORE INSERT ON context_audit "
                       "WHEN NEW.action='pir.read' AND NEW.decision='allow' "
                       "BEGIN SELECT RAISE(ABORT,'fixture audit unavailable'); END")
        blocked_pir = client.get("/api/mssp/customers/%s/pirs/%s" % (a, pir_id), headers=alpha)
        assert blocked_pir.status_code == 503, blocked_pir.text
        assert "Decide whether" not in blocked_pir.text
        with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db, db:
            db.execute("DROP TRIGGER fixture_pir_audit_failure")

        # CTI-26 relevance assessments over the real HTTP boundary.
        assert client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, pir_id), headers=alpha,
                           json={**relevance_body, "unknown": "value"}).status_code == 422
        assert client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, pir_id), headers=alpha,
                           json={**relevance_body, "rationale": ""}).status_code == 422
        assert client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, pir_id), headers=alpha,
                           json={**relevance_body, "claim_id": None}).status_code == 422
        assert client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, pir_id), headers=alpha,
                           json={**relevance_body, "evidence_record_id": str(uuid4())}).status_code == 422
        assert client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, pir_id), headers=alpha,
                           json={**relevance_body, "applicability": "BOGUS"}).status_code == 422
        assert client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, pir_id), headers=alpha,
                           json={**relevance_body, "pir_revision_id": "not-a-uuid"}).status_code == 422
        assert client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, pir_id), headers=alpha,
                           json={**relevance_body, "telemetry_scope": {
                               "instance_id": one, "domain_id": str(uuid4()),
                               "log_source_type_id": log_source}}).status_code == 422
        assert client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, pir_id), headers=alpha,
                           json={**relevance_body, "telemetry_scope": {
                               "instance_id": one, "domain_id": domain}}).status_code == 422
        assert client.get("/api/mssp/customers/%s/pirs/%s/relevance?limit=0" % (a, pir_id),
                          headers=alpha).status_code == 422
        assert client.get("/api/mssp/customers/%s/pirs/%s/relevance?offset=-1" % (a, pir_id),
                          headers=alpha).status_code == 422
        assert client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, "not-a-uuid"),
                           headers=alpha, json=relevance_body).status_code == 404

        retired_assessment = client.post(
            "/api/mssp/customers/%s/pirs/%s/relevance" % (a, pir_id),
            headers={**alpha, "X-Request-ID": "cti26-http-relevance"}, json=relevance_body)
        assert retired_assessment.status_code == 201, retired_assessment.text
        assert retired_assessment.headers["cache-control"] == "no-store"
        assert retired_assessment.headers["x-request-id"] == "cti26-http-relevance"
        retired_view = retired_assessment.json()
        assert retired_view["recorded"] == {"applicability": "MATCHED", "pir_alignment": "ALIGNED",
                                            "telemetry_feasibility": "AVAILABLE"}
        assert retired_view["effective"] == {"applicability": "MATCHED", "pir_alignment": "UNKNOWN",
                                             "telemetry_feasibility": "AVAILABLE"}
        assert retired_view["overall"] == "UNKNOWN"
        assert retired_view["reason_codes"] == ["PIR_NOT_ACTIVE"]
        assert retired_view["reason_code"] == "PIR_NOT_ACTIVE"
        assert retired_view["inventory_revision_id"] == revision
        assert retired_view["inventory_revision_state"] == "VERIFIED"
        assert retired_view["telemetry_scope"] == relevance_body["telemetry_scope"]

        draft_pir = client.post("/api/mssp/customers/%s/pirs" % a, headers=alpha,
                                json={**pir_body, "decision": "Draft relevance PIR"}).json()
        draft_assessment = client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, draft_pir["id"]),
                                       headers=alpha,
                                       json={**relevance_body, "pir_revision_id": draft_pir["revision"]["id"]})
        assert draft_assessment.status_code == 201, draft_assessment.text
        assert draft_assessment.json()["reason_codes"] == ["PIR_NOT_ACTIVE"]
        assert client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, draft_pir["id"]),
                           headers=alpha, json=relevance_body).status_code == 409

        active_pir = client.post("/api/mssp/customers/%s/pirs" % a, headers=alpha,
                                 json={**pir_body, "decision": "Active relevance PIR"}).json()
        active_ready = client.post("/api/mssp/customers/%s/pirs/%s/revisions/%s/activate"
                                   % (a, active_pir["id"], active_pir["revision"]["id"]),
                                   headers=verifier, json={})
        assert active_ready.status_code == 200, active_ready.text

        first_assessment = client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, active_pir["id"]),
                                       headers=alpha, json=relevance_body)
        assert first_assessment.status_code == 201, first_assessment.text
        first_view = first_assessment.json()
        assert first_view["reason_codes"] == []
        assert first_view["overall"] == "MATCHED"
        assert first_view["inventory_revision_id"] == revision
        assert first_view["inventory_revision_state"] == "VERIFIED"

        unavailable = client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, active_pir["id"]),
                                  headers=alpha,
                                  json={**relevance_body, "telemetry_feasibility": "UNAVAILABLE"})
        assert unavailable.status_code == 201
        assert unavailable.json()["effective"]["telemetry_feasibility"] == "UNKNOWN"
        assert unavailable.json()["overall"] == "UNKNOWN"
        assert unavailable.json()["reason_codes"] == ["TELEMETRY_UNVERIFIED"]

        not_matched = client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, active_pir["id"]),
                                  headers=alpha,
                                  json={**relevance_body, "applicability": "NOT_MATCHED",
                                        "rationale": "no matching claim in the PIR window"})
        assert not_matched.status_code == 201, not_matched.text
        assert not_matched.json()["effective"]["applicability"] == "NOT_MATCHED"
        assert not_matched.json()["overall"] == "NOT_MATCHED"

        correction = client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, active_pir["id"]),
                                 headers=alpha,
                                 json={**relevance_body, "supersedes_id": first_view["id"]})
        assert correction.status_code == 201, correction.text
        assert correction.json()["supersedes_id"] == first_view["id"]

        evidence = client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, active_pir["id"]),
                               headers=alpha,
                               json={**relevance_body, "claim_id": None,
                                     "evidence_record_id": str(uuid4())})
        assert evidence.status_code == 201, evidence.text
        assert evidence.json()["claim_id"] is None and evidence.json()["evidence_record_id"]

        unscoped_body = {key: value for key, value in relevance_body.items() if key != "telemetry_scope"}
        unscoped = client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, active_pir["id"]),
                               headers=alpha, json=unscoped_body)
        assert unscoped.status_code == 201, unscoped.text
        assert unscoped.json()["telemetry_scope"] is None
        assert unscoped.json()["effective"]["telemetry_feasibility"] == "UNKNOWN"
        assert unscoped.json()["reason_codes"] == ["TELEMETRY_UNOBSERVED"]

        history = client.get("/api/mssp/customers/%s/pirs/%s/relevance?limit=2&offset=1"
                             % (a, active_pir["id"]), headers=alpha)
        assert history.status_code == 200
        assert history.json()["total"] == 6 and len(history.json()["items"]) == 2
        full_history = client.get("/api/mssp/customers/%s/pirs/%s/relevance?limit=10"
                                  % (a, active_pir["id"]), headers=alpha).json()
        assert full_history["items"][0]["id"] == unscoped.json()["id"]
        assert full_history["items"][1]["id"] == evidence.json()["id"]
        assert full_history["items"][2]["id"] == correction.json()["id"]

        for statement, params in (
                ("UPDATE relevance_assessments SET rationale='rewritten' WHERE id=?", (first_view["id"],)),
                ("DELETE FROM relevance_assessments WHERE id=?", (first_view["id"],))):
            with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db:
                try:
                    db.execute(statement, params)
                except sqlite3.IntegrityError:
                    pass
                else:
                    raise AssertionError("append-only relevance row was mutated: " + statement)

        assert client.put("/api/mssp/admin/customers/%s/grants/%s" % (a, ids["bravo"]),
                          headers=admin).status_code == 200
        denied_relevance = client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (a, active_pir["id"]),
                                       headers=bravo,
                                       json={**relevance_body, "rationale": "sensitive relevance rationale"})
        assert denied_relevance.status_code == 403
        assert denied_relevance.json() == {"detail": "Context capability required"}

        # CTI-31 evidence relevance over the real HTTP boundary.
        evidence_url = "/api/mssp/customers/%s/evidence/%s/relevance" % (a, evidence_id)
        evidence_body = {"pir_id": active_pir["id"], "applicability": "MATCHED",
                         "pir_alignment": "ALIGNED", "telemetry_feasibility": "AVAILABLE",
                         "rationale": "shared evidence matches P1 scope",
                         "telemetry_scope": relevance_body["telemetry_scope"]}
        assert client.get(evidence_url).status_code == 401
        assert client.post(evidence_url, json=evidence_body).status_code == 401
        assert client.get("/api/mssp/customers/%s/evidence/%s/relevance"
                          % (a, tombstoned_evidence_id), headers=alpha).status_code == 404
        missing_evidence = client.get("/api/mssp/customers/%s/evidence/%s/relevance"
                                      % (a, str(uuid4())), headers=alpha)
        assert missing_evidence.status_code == 404
        assert missing_evidence.json() == {"detail": "Evidence record not found"}
        assert client.post("/api/mssp/customers/%s/evidence/%s/relevance"
                           % (a, tombstoned_evidence_id), headers=alpha,
                           json=evidence_body).status_code == 404
        for invalid in ({"evidence_record_id": evidence_id}, {"claim_id": str(uuid4())},
                        {"unknown": "value"}):
            assert client.post(evidence_url, headers=alpha,
                               json={**evidence_body, **invalid}).status_code == 422
        assert client.get(evidence_url + "?limit=0", headers=alpha).status_code == 422
        denied_evidence = client.post(evidence_url, headers=bravo, json=evidence_body)
        assert denied_evidence.status_code == 403
        assert denied_evidence.json() == {"detail": "Context capability required"}

        assert client.put("/api/mssp/admin/context-permissions/%s/PIR_MANAGE" % ids["bravo"],
                          headers=admin, json={"enabled": True}).status_code == 200
        assert client.put("/api/mssp/admin/customers/%s/grants/%s" % (b, ids["verifier"]),
                          headers=admin).status_code == 200
        b_pir = client.post("/api/mssp/customers/%s/pirs" % b, headers=bravo,
                            json={**pir_body, "decision": "B evidence PIR"}).json()
        assert client.post("/api/mssp/customers/%s/pirs/%s/revisions/%s/activate"
                           % (b, b_pir["id"], b_pir["revision"]["id"]),
                           headers=verifier, json={}).status_code == 200
        b_evidence = client.post("/api/mssp/customers/%s/evidence/%s/relevance" % (b, evidence_id),
                                 headers=bravo,
                                 json={"pir_id": b_pir["id"], "applicability": "MATCHED",
                                       "pir_alignment": "ALIGNED",
                                       "telemetry_feasibility": "AVAILABLE",
                                       "rationale": "B sees the same shared evidence"})
        assert b_evidence.status_code == 201, b_evidence.text
        b_view = b_evidence.json()
        assert b_view["overall"] == "UNKNOWN" and b_view["reason_code"] == "INVENTORY_MISSING"
        assert client.post(evidence_url, headers=alpha,
                           json={**evidence_body, "pir_id": b_pir["id"]}).status_code == 404

        created_evidence = client.post(evidence_url,
                                       headers={**alpha, "X-Request-ID": "cti31-http-evidence"},
                                       json=evidence_body)
        assert created_evidence.status_code == 201, created_evidence.text
        assert created_evidence.headers["cache-control"] == "no-store"
        assert created_evidence.headers["x-request-id"] == "cti31-http-evidence"
        created_view = created_evidence.json()
        assert created_view["evidence_record_id"] == evidence_id
        assert created_view["overall"] == "MATCHED"
        assert created_view["inventory_revision_state"] == "VERIFIED"

        a_history = client.get(evidence_url,
                               headers={**alpha, "X-Request-ID": "cti31-http-evidence-list"})
        assert a_history.status_code == 200, a_history.text
        assert a_history.headers["cache-control"] == "no-store"
        assert a_history.headers["x-request-id"] == "cti31-http-evidence-list"
        a_listing = a_history.json()
        assert a_listing["total"] == 1
        assert [item["id"] for item in a_listing["items"]] == [created_view["id"]]
        assert set(a_listing["evidence"]) == {
            "id", "provider_id", "tool_name", "object_type", "external_id", "version",
            "title", "state", "content_hash", "as_of", "retrieved_at", "freshness",
            "source_url", "license_class", "attribution", "truncated", "supersedes_id"}
        for private in ("body", "summary", "fields_json", "claims"):
            assert private not in a_listing["evidence"]
        b_history = client.get("/api/mssp/customers/%s/evidence/%s/relevance" % (b, evidence_id),
                               headers=bravo)
        assert b_history.status_code == 200, b_history.text
        assert [item["id"] for item in b_history.json()["items"]] == [b_view["id"]]

        empty_customer = client.post("/api/mssp/customers", headers=alpha,
                                     json={"display_name": "Synthetic C"}).json()["id"]
        assert client.put("/api/mssp/admin/customers/%s/grants/%s" % (empty_customer, ids["verifier"]),
                          headers=admin).status_code == 200
        empty_pir = client.post("/api/mssp/customers/%s/pirs" % empty_customer, headers=alpha,
                                json={**pir_body, "decision": "Empty inventory PIR"}).json()
        assert client.post("/api/mssp/customers/%s/pirs/%s/revisions/%s/activate"
                           % (empty_customer, empty_pir["id"], empty_pir["revision"]["id"]),
                           headers=verifier, json={}).status_code == 200
        empty = client.post("/api/mssp/customers/%s/pirs/%s/relevance" % (empty_customer, empty_pir["id"]),
                            headers=alpha,
                            json={**unscoped_body, "applicability": "NOT_MATCHED",
                                  "pir_alignment": "NOT_ALIGNED", "telemetry_feasibility": "UNAVAILABLE",
                                  "rationale": "no matching events were observed"})
        assert empty.status_code == 201, empty.text
        assert empty.json()["recorded"]["applicability"] == "NOT_MATCHED"
        assert empty.json()["effective"] == {"applicability": "UNKNOWN", "pir_alignment": "NOT_ALIGNED",
                                             "telemetry_feasibility": "UNKNOWN"}, empty.text
        assert empty.json()["overall"] == "UNKNOWN"
        assert empty.json()["reason_codes"] == ["INVENTORY_MISSING"]
        assert empty.json()["inventory_revision_id"] is None
        assert empty.json()["inventory_revision_state"] == "MISSING"

        relevance_audit = client.get("/api/mssp/admin/context-audit?customer_id=%s&limit=100" % a,
                                     headers=admin).json()["items"]
        serialized = json.dumps(relevance_audit)
        for secret in ("claim matches P1 scope", "no matching claim in the PIR window",
                       "sensitive relevance rationale", "Synthetic C"):
            assert secret not in serialized
        assert any(event["action"] == "relevance.create" and event["decision"] == "allow"
                   and event["request_id"] == "cti26-http-relevance" for event in relevance_audit)
        denied_events = [event for event in relevance_audit
                         if event["action"] == "relevance.create" and event["decision"] == "deny"]
        assert any(event["actor_id"] == ids["bravo"] and event["reason_code"] == "CAPABILITY_REQUIRED"
                   for event in denied_events)

        with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db, db:
            db.execute("CREATE TRIGGER fixture_relevance_audit_failure BEFORE INSERT ON context_audit "
                       "WHEN NEW.action='relevance.list' AND NEW.decision='allow' "
                       "BEGIN SELECT RAISE(ABORT,'fixture audit unavailable'); END")
        blocked_relevance = client.get("/api/mssp/customers/%s/pirs/%s/relevance" % (a, active_pir["id"]),
                                       headers=alpha)
        assert blocked_relevance.status_code == 503, blocked_relevance.text
        assert "claim matches P1 scope" not in blocked_relevance.text
        with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db, db:
            db.execute("DROP TRIGGER fixture_relevance_audit_failure")

        with patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
            assert client.get("/api/mssp/qradar/instances", headers=admin).status_code == 403
            assert client.get(evidence_url, headers=alpha).status_code == 403

        final_audit = client.get("/api/mssp/admin/context-audit?limit=100", headers=admin).json()
        Path("scenario.json").write_text(json.dumps({
            "customer": a, "revision": revision,
            "hash": verified.json()["content_hash"],
            "pir": pir_id, "pir_active_revision": second_revision,
            "relevance_total": 1, "relevance_first_id": retired_view["id"],
            "audit_total": final_audit["total"],
            "audit_first_id": final_audit["items"][0]["id"],
            "audit_first_sequence": final_audit["items"][0]["sequence"]}))
    restarted = subprocess.run([sys.executable, __file__, "--reopen"], cwd=Path.cwd(),
                               capture_output=True, text=True, timeout=60)
    assert restarted.returncode == 0, restarted.stderr
    print(restarted.stdout.strip())
    print("M2 HTTP: dictionary, capabilities, draft/verify, isolation 404, audit, no-store: PASS")


def scenario_unknown_version():
    from unittest.mock import patch
    import auth_service as auth
    from fastapi.testclient import TestClient
    from customer_registry import CustomerRegistry

    private = Path("customer_private")
    private.mkdir(exist_ok=True)
    path = private / "context.db"
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE sentinel(value TEXT)")
        db.execute("INSERT INTO sentinel VALUES('keep')")
        db.execute("PRAGMA user_version=999")
    registry = CustomerRegistry(private / "registry.db", auth.get_user_by_id)
    password = os.environ["CTI24_FIXTURE_PASSWORD"]
    with patch("socket.getaddrinfo", side_effect=AssertionError("External DNS forbidden")):
        with TestClient(app_for(registry, None)) as client:
            response = client.post("/api/auth/login", json={"username": "admin", "password": password})
            assert response.status_code == 200, response.text
            blocked = client.get("/api/mssp/qradar/instances",
                                 headers={"Authorization": "Bearer " + response.json()["token"]})
            assert blocked.status_code == 503, blocked.text
            assert blocked.json() == {"detail": "Customer context unavailable"}
            assert blocked.headers["cache-control"] == "no-store"
            assert "sentinel" not in blocked.text
    with contextlib.closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 999
        assert db.execute("SELECT * FROM sentinel").fetchall() == [("keep",)]
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE name='inventory_revisions'").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE name IN ('pirs','pir_revisions')").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE name='relevance_assessments'").fetchone()[0] == 0
    print("Unknown context.db schema version: 503, no schema write: PASS")


def scenario_evidence_unavailable():
    from unittest.mock import patch
    import auth_service as auth
    from fastapi.testclient import TestClient
    from customer_registry import CustomerRegistry
    from customer_context import CustomerContext

    private = Path("customer_private")
    private.mkdir(exist_ok=True)
    registry = CustomerRegistry(private / "registry.db", auth.get_user_by_id)

    def unavailable(evidence_id):
        raise RuntimeError("fixture shared evidence unavailable")

    context = CustomerContext(private / "context.db", auth.get_user_by_id, registry.open,
                              now=lambda: FIXED_NOW, grant_lookup=registry.administration,
                              evidence_lookup=unavailable)
    password = os.environ["CTI24_FIXTURE_PASSWORD"]

    def login(client, name):
        response = client.post("/api/auth/login", json={"username": name, "password": password})
        assert response.status_code == 200, response.text
        token = response.json()["token"]
        client.cookies.clear()
        return {"Authorization": "Bearer " + token}

    with patch("socket.getaddrinfo", side_effect=AssertionError("External DNS forbidden")):
        with TestClient(app_for(registry, context)) as client:
            auth.create_user("alpha", password)
            ids = {name: auth.get_user_by_username(name)["id"]
                   for name in ["admin", "alpha"]}
            admin = login(client, "admin")
            alpha = login(client, "alpha")
            assert client.put("/api/mssp/admin/create-permissions/" + ids["alpha"], headers=admin,
                              json={"enabled": True}).status_code == 200
            customer = client.post("/api/mssp/customers", headers=alpha,
                                   json={"display_name": "Synthetic Evidence Failure"}).json()["id"]
            response = client.get(
                "/api/mssp/customers/%s/evidence/%s/relevance" % (customer, uuid4()),
                headers={**alpha, "X-Request-ID": "cti31-evidence-503"})
            assert response.status_code == 503, response.text
            assert response.json() == {"detail": "Customer context unavailable"}
            assert response.headers["cache-control"] == "no-store"
            assert response.headers["x-request-id"] == "cti31-evidence-503"
            assert "fixture shared evidence unavailable" not in response.text
    print("Evidence lookup RuntimeError: fixed 503 without exception text: PASS")


def scenario_legacy():
    from unittest.mock import patch
    import auth_service as auth
    from fastapi.testclient import TestClient
    from customer_registry import CustomerRegistry
    from customer_context import SCHEMA

    private = Path("customer_private")
    private.mkdir(exist_ok=True)
    path = private / "context.db"
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        for statement in SCHEMA:
            if statement.startswith("CREATE ") and "relevance_assessments" in statement:
                continue
            db.execute(statement)
        db.execute("PRAGMA user_version=1")
    registry = CustomerRegistry(private / "registry.db", auth.get_user_by_id)
    password = os.environ["CTI24_FIXTURE_PASSWORD"]
    original_connect = socket.socket.connect

    def local_only(sock, address):
        if isinstance(address, tuple) and address[0].startswith("127."):
            return original_connect(sock, address)
        raise AssertionError("External sockets forbidden")

    def login(client, name):
        response = client.post("/api/auth/login", json={"username": name, "password": password})
        assert response.status_code == 200, response.text
        token = response.json()["token"]
        client.cookies.clear()
        return {"Authorization": "Bearer " + token}

    pir_body = {
        "decision": "Decide whether to fund EDR coverage for the finance segment",
        "question": "Which finance-segment hosts lack process-lineage telemetry?",
        "priority": "P1",
        "valid_from": "2026-11-01",
        "valid_until": "2027-03-01",
        "review_interval_days": 30,
        "rationale": "Budget decision due in Q1",
    }
    with patch("socket.socket.connect", new=local_only), \
         patch("socket.getaddrinfo", side_effect=AssertionError("External DNS forbidden")):
        with TestClient(app_for(registry, None)) as client:
            for name in ["alpha", "verifier"]:
                auth.create_user(name, password)
            ids = {name: auth.get_user_by_username(name)["id"]
                   for name in ["admin", "alpha", "verifier"]}
            admin = login(client, "admin")
            alpha = login(client, "alpha")
            verifier = login(client, "verifier")
            assert client.put("/api/mssp/admin/create-permissions/" + ids["alpha"], headers=admin,
                              json={"enabled": True}).status_code == 200
            customer = client.post("/api/mssp/customers", headers=alpha,
                                   json={"display_name": "Synthetic Legacy"}).json()["id"]
            assert client.put("/api/mssp/admin/customers/%s/grants/%s" % (customer, ids["verifier"]),
                              headers=admin).status_code == 200
            for user, capability in (("alpha", "PIR_MANAGE"), ("verifier", "PIR_APPROVE")):
                provisioned = client.put("/api/mssp/admin/context-permissions/%s/%s"
                                         % (ids[user], capability), headers=admin, json={"enabled": True})
                assert provisioned.status_code == 200, provisioned.text
            pir = client.post("/api/mssp/customers/%s/pirs" % customer, headers=alpha, json=pir_body)
            assert pir.status_code == 201, pir.text
            activated = client.post("/api/mssp/customers/%s/pirs/%s/revisions/%s/activate"
                                    % (customer, pir.json()["id"], pir.json()["revision"]["id"]),
                                    headers=verifier, json={})
            assert activated.status_code == 200, activated.text
            created = client.post("/api/mssp/customers/%s/pirs/%s/relevance"
                                  % (customer, pir.json()["id"]), headers=alpha,
                                  json={"claim_id": str(uuid4()), "applicability": "MATCHED",
                                        "pir_alignment": "ALIGNED", "telemetry_feasibility": "AVAILABLE",
                                        "rationale": "legacy upgrade check"})
            assert created.status_code == 201, created.text
            assert created.json()["inventory_revision_state"] == "MISSING"
            history = client.get("/api/mssp/customers/%s/pirs/%s/relevance"
                                 % (customer, pir.json()["id"]), headers=alpha)
            assert history.status_code == 200, history.text
            assert history.json()["total"] == 1
        with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db:
            assert db.execute("SELECT count(*) FROM context_audit "
                              "WHERE action='schema.ensure'").fetchone()[0] == 1
            assert db.execute("SELECT count(*) FROM sqlite_master "
                              "WHERE name='relevance_assessments'").fetchone()[0] == 1
            assert db.execute("SELECT count(*) FROM sqlite_master "
                              "WHERE name='relevance_assessments_inventory_scope_insert'").fetchone()[0] == 1

    with patch("socket.getaddrinfo", side_effect=AssertionError("External DNS forbidden")):
        with TestClient(app_for(registry, None)) as client:
            alpha = login(client, "alpha")
            reopened = client.get("/api/mssp/customers/%s/pirs/%s/relevance"
                                  % (customer, pir.json()["id"]), headers=alpha)
            assert reopened.status_code == 200, reopened.text
            assert reopened.json()["total"] == 1
    with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db:
        assert db.execute("SELECT count(*) FROM context_audit "
                          "WHERE action='schema.ensure'").fetchone()[0] == 1
    print("Version-1 store without relevance: HTTP relevance upgrade PASS")


def make_backend(folder):
    backend = Path(folder) / "backend"
    backend.mkdir()
    source = Path(__file__).resolve().parent
    for name in ["auth_service.py", "deployment_config.py", "login_throttle.py", "workforce_auth.py",
                 "main.py", "customer_registry.py", "customer_registry_routes.py",
                 "customer_context.py", "customer_context_routes.py", "shared_intel.py",
                 "m5_schema.py", "threadlinqs_client.py", Path(__file__).name]:
        shutil.copyfile(source / name, backend / name)
    shutil.copytree(source / "test_data" / "threadlinqs", backend / "test_data" / "threadlinqs")
    (backend / "data").mkdir()
    with contextlib.closing(sqlite3.connect(backend / "data" / "mantis_ai.db")) as db, db:
        db.execute("CREATE TABLE ai_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        db.executemany("INSERT INTO ai_settings VALUES(?,?)", [
            ("enabled", "true"), ("provider", "openai_compatible"),
            ("api_key", "synthetic-fixture-not-a-live-key"),
            ("base_url", "https://example.invalid/v1")])
    return backend


class ContextHTTPTests(unittest.TestCase):
    def run_scenario(self, argument):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        backend = make_backend(folder.name)
        password = secrets.token_urlsafe(24)
        env = dict(os.environ, MANTIS_MODE="server", MANTIS_SECRET_KEY=secrets.token_hex(32),
                   MANTIS_ADMIN_PASSWORD=password, CTI24_FIXTURE_PASSWORD=password,
                   PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run([sys.executable, str(backend / Path(__file__).name), argument],
                                cwd=backend, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        print(result.stdout.strip())
        return backend

    def test_real_workforce_sessions_and_inventory_roundtrip(self):
        backend = self.run_scenario("--scenario")
        self.assertTrue((backend / "customer_private" / "context.db").exists())

    def test_unknown_schema_version_returns_503(self):
        self.run_scenario("--unknown-version")

    def test_evidence_lookup_failure_returns_fixed_503(self):
        self.run_scenario("--evidence-unavailable")

    def test_version_one_store_without_relevance_upgrades_over_http(self):
        self.run_scenario("--legacy")


if __name__ == "__main__":
    if "--scenario" in sys.argv or "--reopen" in sys.argv:
        scenario("--reopen" in sys.argv)
    elif "--unknown-version" in sys.argv:
        scenario_unknown_version()
    elif "--evidence-unavailable" in sys.argv:
        scenario_evidence_unavailable()
    elif "--legacy" in sys.argv:
        scenario_legacy()
    else:
        unittest.main()
