"""Focused tests for licensing boundaries, metered API billing, live pilot proof, benchmark rigor, and adoption snapshots."""

from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from benchmarks import poison_compare
from benchmarks.judges.locomo import LoCoMoJudge
from benchmarks.signed_results import verify as verify_signed_results
from unimem import cli, entitlements, holdout_io, pilot_live

ROOT = Path(__file__).resolve().parent.parent


def _load_script(name: str):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"scripts.{name}", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestLicensingAndTiers:
    def test_commercial_tier_mapping_preserves_legacy_plans(self):
        assert entitlements.normalize_plan("developer") == "free"
        assert entitlements.normalize_plan("growth") == "team"
        assert entitlements.normalize_plan("enterprise") == "enterprise"
        assert entitlements.normalize_plan("pilot_12w") == "enterprise"
        assert entitlements.commercial_tier("free") == "developer"
        assert entitlements.commercial_tier("team") == "growth"
        assert entitlements.commercial_tier("scale") == "growth"
        assert entitlements.commercial_tier("enterprise") == "enterprise"
        assert entitlements.commercial_tier("sovereign") == "enterprise"
        assert entitlements.describe()["commercial_tier"] in {"developer", "growth", "enterprise"}

    def test_hub_tier_capabilities(self):
        licensing = pytest.importorskip("hub.licensing")
        dev = licensing.tier_capabilities("developer")
        assert dev["local_core"] and dev["holdout_testing"] and dev["auto_withdrawal"]
        assert not dev["managed_hub"] and not dev["sso_oidc_scim"]
        growth = licensing.tier_capabilities("growth")
        assert growth["managed_hub"] and growth["shared_team_memory"] and not growth["enterprise_sla"]
        ent = licensing.tier_capabilities("enterprise")
        assert ent["sso_oidc_scim"] and ent["kms_envelope_encryption"] and ent["enterprise_sla"]
        pilot = licensing.tier_capabilities("pilot_12w")
        assert pilot["enterprise_sla"] and pilot["managed_connectors"]


class TestMeteredApiBilling:
    def test_plans_and_overage_math(self):
        plans = pytest.importorskip("hub.plans")
        assert plans.get("developer").monthly_recalls_included == 50_000
        assert plans.get("growth").monthly_price_usd == 29
        assert plans.get("growth").monthly_recalls_included == 100_000
        summary = plans.recall_usage_summary(plans.get("growth"), 110_000)
        assert summary["remaining"] == 0
        assert summary["overage_recalls"] == 10_000
        assert summary["estimated_overage_usd"] == pytest.approx(6.0)
        assert summary["writes_billed"] is False
        assert summary["outcomes_billed"] is False
        ent = plans.get("enterprise")
        assert ent.annual_price_usd == 30_000
        assert ent.annual_recalls_included == 60_000_000
        assert plans.get("pilot_12w").term_price_usd == 7_500

    def test_stripe_settings_support_new_tiers(self):
        billing = pytest.importorskip("hub.billing")
        settings = billing.StripeSettings(
            secret_key="sk_test",
            webhook_secret="whsec_test",
            price_growth="price_g",
            price_enterprise="price_e",
            price_pilot_12w="price_p",
        )
        assert settings.checkout_configured is True
        assert settings.price_for_plan("growth") == "price_g"
        assert settings.price_for_plan("enterprise") == "price_e"
        assert settings.price_for_plan("pilot_12w") == "price_p"
        assert settings.plan_for_price("price_g") == "growth"
        assert settings.plan_for_price("price_p") == "pilot_12w"


class TestLivePilotAndConsole:
    def test_verify_connector_zendesk_intercom_github_and_bad_sig(self):
        now = datetime(2026, 12, 26, 4, 0, 0, tzinfo=timezone.utc)
        secret = "test-webhook-secret"

        # Zendesk solved event
        zd_body = json.dumps(
            {
                "id": "zd-evt-1",
                "type": "zen:event-type:ticket.status_changed",
                "detail": {"id": "ticket-42"},
                "event": {"previous": "OPEN", "current": "SOLVED"},
            }
        ).encode("utf-8")
        stamp = now.isoformat().replace("+00:00", "Z")
        zd_sig = base64.b64encode(
            hmac.new(secret.encode("utf-8"), stamp.encode("utf-8") + zd_body, hashlib.sha256).digest()
        ).decode("ascii")
        zd_res = pilot_live.verify_connector_event(
            "zendesk",
            {"x-zendesk-webhook-signature": zd_sig, "x-zendesk-webhook-signature-timestamp": stamp},
            zd_body,
            secret,
            now=now,
        )
        assert zd_res["verified"] is True
        assert zd_res["signals"][0]["kind"] == "success"
        assert zd_res["signals"][0]["occasion_id"] == "ticket-42"

        # Bad Zendesk signature must fail
        with pytest.raises(ValueError, match="does not match"):
            pilot_live.verify_connector_event(
                "zendesk",
                {"x-zendesk-webhook-signature": "bad", "x-zendesk-webhook-signature-timestamp": stamp},
                zd_body,
                secret,
                now=now,
            )

        # Intercom closed event (fresh created_at)
        ic_body = json.dumps(
            {
                "id": "ic-1",
                "created_at": int(now.timestamp()),
                "topic": "conversation.admin.closed",
                "data": {"item": {"id": "conv-77"}},
            }
        ).encode("utf-8")
        ic_sig = "sha1=" + hmac.new(secret.encode("utf-8"), ic_body, hashlib.sha1).hexdigest()
        ic_res = pilot_live.verify_connector_event("intercom", {"x-hub-signature": ic_sig}, ic_body, secret, now=now)
        assert ic_res["signals"][0]["occasion_id"] == "conv-77"

        # Stale Intercom replay must be rejected
        ic_stale = json.dumps(
            {
                "id": "ic-stale",
                "created_at": int(now.timestamp()) - 4 * 3600,
                "topic": "conversation.admin.closed",
                "data": {"item": {"id": "conv-77"}},
            }
        ).encode("utf-8")
        ic_stale_sig = "sha1=" + hmac.new(secret.encode("utf-8"), ic_stale, hashlib.sha1).hexdigest()
        with pytest.raises(ValueError, match="freshness window"):
            pilot_live.verify_connector_event(
                "intercom", {"x-hub-signature": ic_stale_sig}, ic_stale, secret, now=now
            )

        # Oversized webhook payload must be rejected
        with pytest.raises(ValueError, match="byte limit"):
            pilot_live.verify_connector_event("github", {}, b"x" * (pilot_live.MAX_WEBHOOK_BYTES + 1), secret, now=now)

        # GitHub CI check_run failure event
        gh_body = json.dumps(
            {
                "action": "completed",
                "check_run": {"id": 99, "head_sha": "abc123", "conclusion": "failure"},
            }
        ).encode("utf-8")
        gh_sig = "sha256=" + hmac.new(secret.encode("utf-8"), gh_body, hashlib.sha256).hexdigest()
        gh_res = pilot_live.verify_connector_event(
            "github",
            {"x-hub-signature-256": gh_sig, "x-github-event": "check_run", "x-github-delivery": "dlv-1"},
            gh_body,
            secret,
            now=now,
        )
        assert gh_res["signals"][0]["kind"] == "failure"
        assert gh_res["signals"][0]["occasion_id"] == "abc123"

    def test_business_kpis_and_signed_live_report(self, tmp_path):
        pytest.importorskip("cryptography")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

        from unimem.measure import CausalMemory

        store = tmp_path / "mem"
        store.mkdir()
        holdout_io.configure(str(store), rate=0.5, salt="pilot-live-test-salt")
        memories = [
            {"id": "verify-owner", "text": "Verify owner before password reset."},
            {"id": "legacy-refund-api", "text": "Call deprecated v1 refund endpoint."},
        ]
        cm = CausalMemory(lambda _q: memories, root=str(store), durable=True)
        import random

        rng = random.Random(7)
        telemetry_rows = []
        for i in range(400):
            occ = f"ticket-{i}"
            shown = cm.recall("refund request", occasion_id=occ)
            ids = {m["id"] for m in shown}
            p = 0.50 + (0.25 if "verify-owner" in ids else 0.0) + (-0.25 if "legacy-refund-api" in ids else 0.0)
            ok = rng.random() < max(0.05, min(0.95, p))
            cm.record_outcome(occ, succeeded=ok)
            arm = "treatment" if "verify-owner" in ids else "control"
            telemetry_rows.append(
                {
                    "occasion_id": occ,
                    "arm": arm,
                    "recall_latency_ms": 12.0 + (i % 5),
                    "resolution_seconds": 180.0 if arm == "treatment" else 240.0,
                    "token_overhead": 350,
                    "cost_usd": 0.04 if arm == "treatment" else 0.05,
                    "reopened_or_escalated": (not ok),
                }
            )

        priv = Ed25519PrivateKey.generate()
        priv_pem = priv.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        pub_hex = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        key_file = tmp_path / "key.pem"
        key_file.write_bytes(priv_pem)
        tel_file = tmp_path / "telemetry.jsonl"
        tel_file.write_text("\n".join(json.dumps(r) for r in telemetry_rows) + "\n", encoding="utf-8")
        out_json = tmp_path / "proof.json"
        out_md = tmp_path / "proof.md"

        rc = cli.main(
            [
                "pilot",
                "report",
                "--dest",
                str(store),
                "--workflow",
                "zendesk-tier1",
                "--source-mode",
                "live",
                "--telemetry",
                str(tel_file),
                "--signing-key",
                str(key_file),
                "--out-json",
                str(out_json),
                "--out-md",
                str(out_md),
            ]
        )
        assert rc == 0
        envelope = json.loads(out_json.read_text(encoding="utf-8"))
        verified = verify_signed_results(envelope, trusted_key=pub_hex)
        assert verified["source_mode"] == "live"
        assert verified["workflow"] == "zendesk-tier1"
        assert verified["integrity_audit"]["verdict"] == "SOUND"
        assert verified["business_kpis"]["time"]["median_recall_latency_ms"] is not None
        assert verified["business_kpis"]["cost"]["cost_per_task_delta_usd"] == pytest.approx(-0.01)
        assert verified["business_kpis"]["risk"]["harmful_rules_withdrawn"] >= 1
        assert verified["business_kpis"]["cx"]["reopen_or_escalation_delta_pts"] is not None
        md = out_md.read_text(encoding="utf-8")
        assert "Time" in md and "Cost" in md and "Risk" in md and "CX" in md
        assert "rcpt-" in md

    def test_console_renders_live_impact_panel_and_recall_tile(self):
        console = pytest.importorskip("hub.console")
        html_out = console._render_live_impact_panel(
            {
                "integrity": {"verdict": "SOUND"},
                "source_mode": "live",
                "effects": [
                    {"title": "verify-owner", "verdict": "HELPS"},
                    {"title": "legacy-refund-api", "verdict": "HURTS"},
                ],
            },
            {
                "telemetry": {
                    "median_recall_latency_ms": 14.5,
                    "resolution_time_delta_pct": -18.2,
                    "cost_per_task_delta_usd": -0.012,
                    "token_overhead_avg": 420,
                    "reopen_or_escalation_delta_pct": -9.5,
                }
            },
        )
        assert "Live Holdout Proof &amp; Business Impact" in html_out
        assert "14.5 ms" in html_out
        assert "1 withdrawn" in html_out
        assert "One-click rollback" in html_out
        assert "verify-owner" in html_out and "legacy-refund-api" in html_out

        overview_html = console._render_overview(
            {
                "entitlements": {
                    "plan": "growth",
                    "period": "2026-12",
                    "api_recalls": {"used": 1200, "allowance": 100000, "estimated_overage_usd": 0.0},
                    "traces": {"used": 10, "limit": -1},
                    "agents": {"active": 2, "limit": 25},
                },
                "search": {"searches": 1200, "searches_with_terms": 1000, "miss_rate": 0.05},
                "recent": {"traces": []},
            },
            {"experiment_running": False},
        )
        assert "API recalls this month" in overview_html
        assert "Writes &amp; outcomes free" in overview_html


class TestBenchmarkRigor:
    def test_locomo_judge_flags_self_grading_and_emits_deterministic_scores(self, capsys):
        judge = LoCoMoJudge(model="gpt-4o")
        out = judge.grade(
            {"question": "What color is the folder?", "answer": "blue folder", "category": 4},
            "The blue folder",
            answer_model="gpt-4o",
            complete_fn=lambda _prompt: ('{"label": "CORRECT", "explanation": "Matches."}', {}),
        )
        assert out["self_graded"] is True
        assert out["token_f1"] == pytest.approx(1.0)
        assert out["exact_match"] is True
        assert "self_graded=true" in capsys.readouterr().err

        with pytest.raises(ValueError, match="self-grading rejected"):
            judge.grade(
                {"question": "What?", "answer": "blue", "category": 4},
                "blue",
                answer_model="gpt-4o",
                strict_independent_judge=True,
                complete_fn=lambda _prompt: ('{"label": "CORRECT"}', {}),
            )

    def test_poison_compare_catches_harmful_memories_and_skips_missing_vendors(self):
        report = poison_compare.run_comparison(seeds=1, occasions=3000, lag=30, missing=0.1, rate=0.5, vendors=["mem0"])
        by_policy = {p["policy"]: p for p in report["policies"]}
        assert by_policy["deliver-all (RAG/storage baseline)"]["harmful_memories_caught"] == 0.0
        assert by_policy["unimem@0.5"]["harmful_memories_caught"] >= 1.0
        assert by_policy["unimem@0.5"]["false_withdrawals"] == 0.0
        assert (
            by_policy["unimem@0.5"]["harmful_deliveries"]
            < by_policy["deliver-all (RAG/storage baseline)"]["harmful_deliveries"]
        )
        assert report["vendor_adapters"][0]["vendor"] == "mem0"
        assert report["vendor_adapters"][0]["status"] in {"skipped", "ready"}


class TestAdoptionSnapshot:
    def test_collect_snapshot_handles_published_and_unpublished_packages(self):
        snap_mod = _load_script("adoption_snapshot")

        def fake_fetch(url: str, headers: dict[str, str]):
            if url == "https://api.github.com/repos/varma61923/unimem":
                return 200, {"stargazers_count": 12, "forks_count": 3, "subscribers_count": 4, "open_issues_count": 1}
            if url.endswith("/traffic/clones"):
                return 200, {"count": 40, "uniques": 15}
            if url.endswith("/traffic/views"):
                return 200, {"count": 120, "uniques": 50}
            if "pypi.org/pypi/unimem-client/json" in url:
                return 200, {"info": {"version": "1.0.0"}}
            if "pypistats.org/api/packages/unimem-client/recent" in url:
                return 200, {"data": {"last_day": 5, "last_week": 20, "last_month": 80}}
            if "pypi.org/" in url:
                return 404, {"error": "Not Found"}
            if "api.npmjs.org" in url:
                return 404, {"error": "Not Found"}
            return 404, {}

        snap = snap_mod.collect_snapshot(github_token="tok", as_of="2026-12-26", fetcher=fake_fetch)
        assert snap["runtime_telemetry"] is False
        assert snap["github"]["stars"] == 12
        assert snap["github"]["clones_14d"] == 40
        by_pypi = {item["package"]: item for item in snap["pypi"]}
        assert by_pypi["unimem-client"]["downloads_last_month"] == 80
        assert by_pypi["unimem"]["status"] == "not_published"
        assert all(item["status"] == "not_published" for item in snap["npm"])
        md = snap_mod.render_markdown(snap)
        assert "As of 2026-12-26" in md
        assert "zero runtime telemetry" in md

    def test_audit_regressions(self, tmp_path):
        from benchmarks.judges.locomo import _models_match

        # 1. Demo-store live spoofing refused
        demo_dir = tmp_path / "demo_store"
        demo_dir.mkdir()
        holdout_io.configure(str(demo_dir), rate=0.5, salt="demo-7", note="unimem demo")
        with pytest.raises(ValueError, match="simulated demo store"):
            pilot_live.build_live_proof_report(str(demo_dir), workflow="demo", source_mode="live")
        sim = pilot_live.build_live_proof_report(str(demo_dir), workflow="demo", source_mode="simulated")
        assert sim["report"]["source_mode"] == "simulated"

        # 2. NaN / Inf / negative telemetry rejected cleanly
        kpis = pilot_live.compute_business_kpis(
            [
                {
                    "arm": "treatment",
                    "recall_latency_ms": float("nan"),
                    "resolution_seconds": -5.0,
                    "token_overhead": float("inf"),
                    "cost_usd": -0.01,
                    "reopened_or_escalated": False,
                }
            ],
            [],
        )
        assert kpis["time"]["median_recall_latency_ms"] is None
        assert kpis["cost"]["avg_token_overhead"] is None
        json.dumps(kpis, allow_nan=False)

        # 3. Cross-provider / date-stamped model matching (distinct variants stay distinct)
        assert _models_match("gemini/gemma-4-31b-it", "gemma-4-31b-it") is True
        assert _models_match("openai/gpt-4o-2024-11-20", "gpt-4o") is True
        assert _models_match("gpt-4o", "gpt-4o-mini") is False

        # 4. Repo path traversal blocked in adoption_snapshot.py
        snap_mod = _load_script("adoption_snapshot")
        for bad in ("../etc", "owner/repo/extra", "owner/..", "./repo"):
            with pytest.raises(ValueError, match="owner/name"):
                snap_mod._validate_repo(bad)

        # 5. poison_compare rejects invalid statistical bounds
        assert poison_compare.main(["--missing", "1.0"]) == 2
        assert poison_compare.main(["--rate", "0.0"]) == 2

        # 6. Console honors non-live default and finite metrics + has rollback anchor
        console = pytest.importorskip("hub.console")
        panel = console._render_live_impact_panel(
            {"integrity": {"verdict": "SOUND"}, "effects": []},
            {"telemetry": {"median_recall_latency_ms": float("nan")}},
        )
        assert "not_tagged" in panel
        assert "Not logged" in panel
        learning_html = console._render_learning(
            {"configured": True, "mode": "adaptive", "experiment_id": "e1", "rate": 0.1},
            is_admin=True,
        )
        assert 'id="learning-restore"' in learning_html
