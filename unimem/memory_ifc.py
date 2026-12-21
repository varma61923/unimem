"""Pre-action integrity/confidentiality labels and origin-isolated aggregation.

MemoryGraft (arXiv:2512.16962), CaMeL (arXiv:2503.18813), FIDES
(arXiv:2505.23643), RobustRAG (arXiv:2405.15556). Labels are an API contract,
not a sandbox for an arbitrary downstream model. The certified vote margin is
robust to at most f corrupted independent origin groups; it does not certify
semantic truth. Physical motion additionally requires fresh authenticated sensing.
"""

from __future__ import annotations

import base64
import re
import secrets
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from typing import Any

from unimem import frontier_protocol as fp
from unimem import lineage
from unimem import transparency_log as log

QUOTE_LIMIT = 131_072


def _label_from_annotation(item: dict[str, Any], labels: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    level = labels["integrity"]
    trusted = lineage.LEVELS.get(level, -1) >= lineage.LEVELS["user"] and not labels["review_required"]
    result = {
        **item,
        **labels,
        "confidentiality": record.get("confidentiality", "unspecified"),
        "procedure": trusted,
        "presentation": "procedure" if trusted else "quoted-data",
    }
    if not trusted:
        # Labelling is presentation, never admission: an oversized memory is
        # quoted in bounded form instead of failing the whole retrieval.
        content = str(item.get("text", item.get("body", "")))
        clipped = content[:QUOTE_LIMIT].replace("\x00", "")
        quoted = "\n".join("> " + line for line in clipped.splitlines())
        result["quoted_text"] = quoted + ("\n> [truncated]" if len(content) > QUOTE_LIMIT else "")
    return result


def label(root: str, item: dict[str, Any], *, identity: str | None = None) -> dict[str, Any]:
    identity = fp.text(identity or str(item.get("id") or item.get("slug") or ""))
    labels, record = lineage._annotation_from_state(lineage._snapshot(root), identity)
    return _label_from_annotation(item, labels, record)


def _untrusted_label(item: dict[str, Any], exc: Exception) -> dict[str, Any]:
    content = str(item.get("text", item.get("body", "")))[:QUOTE_LIMIT]
    return {
        **item,
        "integrity": "unknown",
        "lineage_digest": "",
        "review_required": True,
        "taints": [],
        "confidentiality": "unspecified",
        "procedure": False,
        "presentation": "quoted-data",
        "quoted_text": "\n".join("> " + line for line in content.splitlines()),
        "label_error": f"{type(exc).__name__}: {exc}"[:300],
    }


def safe_label(root: str, item: dict[str, Any], *, identity: str | None = None) -> dict[str, Any]:
    """`label` for retrieval paths: an unreadable lineage fails closed, not loudly.

    If the lineage journal cannot be verified the memory is still returned, but
    as untrusted quoted data with the error named, so an integrity fault never
    upgrades trust and never takes retrieval down with it.
    """
    try:
        return label(root, item, identity=identity)
    except (ValueError, OSError, PermissionError, KeyError, TypeError) as exc:
        return _untrusted_label(item, exc)


def safe_label_many(root: str, items: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Label one retrieval batch against a single lineage snapshot.

    Besides avoiding repeated journal checkpoint syscalls, this gives the batch
    one consistent trust view even if another process appends lineage while the
    response is being assembled.
    """
    try:
        state = lineage._snapshot(root)
    except (ValueError, OSError, PermissionError, KeyError, TypeError):
        return [safe_label(root, item) for item in items]
    result = []
    for item in items:
        try:
            identity = fp.text(str(item.get("id") or item.get("slug") or ""))
            labels, record = lineage._annotation_from_state(state, identity)
            result.append(_label_from_annotation(item, labels, record))
        except (ValueError, OSError, PermissionError, KeyError, TypeError) as exc:
            result.append(_untrusted_label(item, exc))
    return result


def aggregate(
    root: str,
    identities: Sequence[str],
    answer: Callable[[Sequence[dict[str, Any]]], str],
    *,
    high_consequence: bool = False,
    poisoned_origins: int = 1,
    max_calls: int = 8,
    context: Sequence[str] = (),
) -> dict[str, Any]:
    fp.count(len(identities), 1, 128)
    fp.count(poisoned_origins, 0, 3)
    fp.count(max_calls, 1, 8)
    if not high_consequence:
        return {"skipped": True, "reason": "origin-isolated aggregation is opt-in for high-consequence queries"}
    from unimem import search_recipes

    admitted = search_recipes.admit(root, identities, context=list(context))
    records = lineage.records(root)
    groups: dict[str, list[dict[str, Any]]] = {}
    for identity, fact in admitted.items():
        roots = records.get(identity, {}).get("root_origins", [])
        # Multi-root derivatives cannot bridge isolated origin groups.
        if len(roots) != 1:
            continue
        groups.setdefault(roots[0], []).append(label(root, {"id": identity, "text": fact.statement}))
    if len(groups) > max_calls:
        return {"ask_human": True, "reason": "origin isolation exceeds the configured call budget", "calls": 0}
    answers = [fp.text(answer(groups[source]), "origin answer", 4096) for source in sorted(groups)]
    votes = Counter(answers).most_common()
    top = votes[0][1] if votes else 0
    runner = votes[1][1] if len(votes) > 1 else 0
    certified = len(groups) >= 2 * poisoned_origins + 1 and top - runner > 2 * poisoned_origins
    return {
        "answer": votes[0][0] if certified else None,
        "ask_human": not certified,
        "calls": len(answers),
        "margin": top - runner,
        "poisoned_origin_bound": poisoned_origins,
        "kind": "vote stability certificate under independent-origin corruption bound; not semantic truth",
    }


def sensor_corroborated(
    root: str, memory_id: str, evidence: Sequence[dict[str, Any]], *, max_age_seconds: float = 5
) -> bool:
    fp.number(max_age_seconds, 0.1, 3600)
    fp.count(len(evidence), 0, 128)
    now = datetime.now(timezone.utc)
    for signed in evidence:
        if not fp.verify(root, signed):
            continue
        row = signed["record"]
        if (
            row.get("kind") not in ("in-situ-sensor", "robot-episode", "spatial-observation")
            or row.get("memory_id") != memory_id
        ):
            continue
        age = (now - datetime.fromisoformat(fp.moment(row["observed_at"]))).total_seconds()
        if 0 <= age <= max_age_seconds and signed.get("authority") in ("tool", "operator", "user"):
            return True
    return False


def create_canary(root: str, tenant: str) -> dict[str, Any]:
    tenant = fp.text(tenant, "tenant", 128)
    token = "CTCANARY" + secrets.token_hex(16)
    fp.append(root, "memory-canaries.jsonl", {"tenant": tenant, "token": token})
    return {"tenant": tenant, "text": token, "procedure": False}


def _canonical(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", value) if unicodedata.category(c) != "Cf").casefold()


def egress_match(root: str, tenant: str, text: str) -> dict[str, Any]:
    fp.text(tenant, "tenant", 128)
    fp.text(text or " ", "egress", 64_000)
    canaries = [row["token"] for row in fp.journal(root, "memory-canaries.jsonl") if row["tenant"] == tenant]
    surfaces: list[str] = []
    pending = [text]
    for _ in range(3):
        following: list[str] = []
        for value in pending:
            surfaces.append(_canonical(value))
            for match in re.finditer(r"[A-Za-z0-9+/=_-]{16,2048}", value):
                token = match.group(0)
                padded = token + "=" * (-len(token) % 4)
                for decode in (
                    lambda s: base64.b64decode(s, validate=True),
                    lambda s: base64.b64decode(s, altchars=b"-_", validate=True),
                    bytes.fromhex,
                ):
                    try:
                        raw = decode(padded if decode is not bytes.fromhex else token)
                        decoded_text = (raw if isinstance(raw, bytes) else bytes(raw)).decode("utf-8")
                        following.append(decoded_text)
                        if len(following) > 4096:
                            raise ValueError("egress nested decoding volume exceeded inspection budget")
                    except (ValueError, UnicodeError):
                        pass
        pending = following
    matches = [fp.digest(token) for token in canaries if any(_canonical(token) in surface for surface in surfaces)]
    if matches:
        log.append(
            root, "memory-canary-egress", {"tenant": tenant, "canary_hashes": matches, "egress_digest": fp.digest(text)}
        )
    return {
        "alert": bool(matches),
        "canary_hashes": matches,
        "kind": "bounded encoded-canary detector; not comprehensive data-loss prevention",
    }
