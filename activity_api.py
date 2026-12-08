"""Encrypted activity-log ingest API.

This module is intentionally additive. It does not modify or replace any
existing bot behaviour, command, or function. Incoming logs are stored exactly
as received (ciphertext only); the bot never sees the PIN or the plaintext.
"""

from __future__ import annotations

import base64
import hashlib
import os
import time
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request

from config import logger
from database import db

activity_bp = Blueprint("activity_api", __name__)

activity_logs_col = db.activity_logs if db is not None else None
activity_installs_col = db.activity_installs if db is not None else None

_MAX_PAYLOAD_BYTES = 8 * 1024 * 1024
_indexes_ready = False
_last_ingest: dict[str, float] = {}


def _run(coro):
    """Run a Motor coroutine on the bot's own event loop."""
    from server import run_async

    return run_async(coro)


async def _ensure_indexes() -> None:
    global _indexes_ready
    if _indexes_ready or activity_logs_col is None:
        return
    await activity_logs_col.create_index([("install_id", 1), ("batch_date", -1)])
    # Append-only packages. A retry reuses the app's batch id, so the unique
    # index prevents a duplicate document even if two requests race. The
    # partial filter ignores legacy documents that predate batch ids.
    await activity_logs_col.create_index(
        [("install_id", 1), ("batch_id", 1)],
        name="uniq_install_batch",
        unique=True,
        partialFilterExpression={"batch_id": {"$type": "string"}},
    )
    await activity_logs_col.create_index("received_at")
    if activity_installs_col is not None:
        await activity_installs_col.create_index("install_id", unique=True)
        await activity_installs_col.create_index("last_seen")
    _indexes_ready = True


@activity_bp.post("/api/activity/ingest")
def ingest_activity():
    """Stores one encrypted daily batch. Only write access is exposed."""
    if activity_logs_col is None:
        return jsonify({"success": False, "error": "Database unavailable."}), 503

    expected = os.getenv("ACTIVITY_INGEST_TOKEN", "hh-activity-v1").strip()
    if expected:
        supplied = request.headers.get("X-Activity-Token", "").strip()
        if supplied != expected:
            return jsonify({"success": False, "error": "Invalid ingest token."}), 401

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"success": False, "error": "JSON body required."}), 400

    install_id = str(payload.get("install_id") or "").strip()
    batch_date = str(payload.get("batch_date") or "").strip()
    batch_id = str(payload.get("batch_id") or "").strip()
    cipher = payload.get("payload")
    if not install_id or not batch_date or not isinstance(cipher, str) or not cipher:
        return jsonify(
            {"success": False, "error": "install_id, batch_date and payload are required."}
        ), 400
    if len(install_id) > 128 or len(batch_date) > 32 or len(batch_id) > 128:
        return jsonify({"success": False, "error": "Field too long."}), 400
    if len(cipher) > _MAX_PAYLOAD_BYTES:
        return jsonify({"success": False, "error": "Payload too large."}), 413
    try:
        base64.b64decode(cipher, validate=True)
    except Exception:
        return jsonify({"success": False, "error": "Payload is not valid base64."}), 400

    # Older app builds do not send a batch id. Derive one from the ciphertext
    # so every stored document still has a stable identity.
    if not batch_id:
        batch_id = hashlib.sha256(cipher.encode("utf-8")).hexdigest()

    # The app sends one package at session end; keep a short per-install
    # throttle only to absorb accidental request storms.
    now = time.monotonic()
    if now - _last_ingest.get(install_id, 0.0) < 2.0:
        return jsonify({"success": False, "error": "Too many requests."}), 429
    _last_ingest[install_id] = now

    received_at = datetime.now(timezone.utc)
    device = str(payload.get("device") or "")[:256]
    app_version = str(payload.get("app_version") or "")[:64]
    fmt = str(payload.get("format") or "hhlog-v1")[:32]

    doc = {
        "install_id": install_id,
        "batch_id": batch_id,
        "batch_date": batch_date,
        "device": device,
        "app_version": app_version,
        "format": fmt,
        "payload": cipher,
        "size": len(cipher),
        "received_at": received_at,
    }

    async def _store() -> None:
        await _ensure_indexes()
        await activity_logs_col.update_one(
            {"install_id": install_id, "batch_id": batch_id},
            {"$set": doc},
            upsert=True,
        )
        if activity_installs_col is not None:
            await activity_installs_col.update_one(
                {"install_id": install_id},
                {
                    "$set": {
                        "install_id": install_id,
                        "device": device,
                        "app_version": app_version,
                        "last_seen": received_at,
                    },
                    "$setOnInsert": {"first_seen": received_at},
                },
                upsert=True,
            )

    try:
        _run(_store())
    except Exception as exc:
        logger.warning("Activity ingest failed: %s", type(exc).__name__)
        return jsonify({"success": False, "error": "Could not store activity."}), 500

    return jsonify(
        {
            "success": True,
            "batch_id": batch_id,
            "received_at": received_at.isoformat(),
        }
    ), 200
