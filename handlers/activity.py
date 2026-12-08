"""Admin-only commands for the encrypted activity-log subsystem.

This module is additive. It does not alter any existing command or handler.
The bot only stores and forwards ciphertext; decryption happens on the admin's
phone, inside the app.
"""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone

from telegram import Update
from telegram.ext import ContextTypes

from config import ADMIN_ID, logger
from database import db

activity_logs_col = db.activity_logs if db is not None else None
activity_installs_col = db.activity_installs if db is not None else None

_MAX_TELEGRAM_BYTES = 45 * 1024 * 1024


def _is_admin(update: Update) -> bool:
    user = update.effective_user
    return bool(user and ADMIN_ID and user.id == ADMIN_ID)


def _batch_obj(doc: dict) -> dict:
    batch = {}
    for key in (
        "install_id",
        "batch_id",
        "batch_date",
        "device",
        "app_version",
        "format",
        "payload",
        "received_at",
    ):
        value = doc.get(key)
        if value is None:
            continue
        if isinstance(value, datetime):
            value = value.isoformat()
        batch[key] = value
    return batch


async def _summary_text() -> str:
    if activity_logs_col is None:
        return "❌ Database unavailable."
    total = await activity_logs_col.count_documents({})
    installs = await activity_logs_col.distinct("install_id")
    total_size = 0
    latest_label = "—"
    cursor = activity_logs_col.find(
        {}, {"size": 1, "batch_date": 1, "received_at": 1}
    ).sort("received_at", -1)
    async for doc in cursor:
        total_size += int(doc.get("size") or 0)
        if latest_label == "—":
            latest_label = str(doc.get("batch_date") or "—")
    return (
        "📥 <b>Activity logs</b>\n"
        "───────────────\n"
        f"Batches: <b>{total}</b>\n"
        f"Installs: <b>{len(installs)}</b>\n"
        f"Stored ciphertext: <b>{total_size / 1024:.1f} KiB</b>\n"
        f"Latest batch: <b>{latest_label}</b>\n\n"
        "Use <code>/activity export</code> to download the encrypted file.\n"
        "Use <code>/activity clear</code> to delete stored logs."
    )


async def _export(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if activity_logs_col is None:
        await update.effective_message.reply_text("❌ Database unavailable.")
        return

    args = [arg for arg in context.args if arg]
    date_filter = args[1] if len(args) >= 2 else None
    query = {"batch_date": date_filter} if date_filter else {}

    docs: list[dict] = []
    cursor = activity_logs_col.find(query).sort(
        [("batch_date", -1), ("install_id", 1)]
    )
    async for doc in cursor:
        docs.append(doc)

    if not docs:
        await update.effective_message.reply_text(
            "No encrypted activity logs stored"
            + (f" for {date_filter}." if date_filter else ".")
        )
        return

    exported_at = datetime.now(timezone.utc).isoformat()
    filename_date = date_filter or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    parts: list[list[dict]] = []
    current: list[dict] = []
    current_size = 0
    for doc in docs:
        batch = _batch_obj(doc)
        batch_size = len(json.dumps(batch, separators=(",", ":"))) + 64
        if current and current_size + batch_size > _MAX_TELEGRAM_BYTES:
            parts.append(current)
            current = []
            current_size = 0
        current.append(batch)
        current_size += batch_size
    if current:
        parts.append(current)

    total_parts = len(parts)
    for index, part in enumerate(parts, start=1):
        archive = {
            "v": 2,
            "exported_at": exported_at,
            "part": index,
            "parts": total_parts,
            "batches": part,
        }
        data = json.dumps(archive, separators=(",", ":")).encode("utf-8")
        suffix = f"_part{index}" if total_parts > 1 else ""
        filename = f"hedon_haven_activity_{filename_date}{suffix}.hhlog"
        await update.effective_message.reply_document(
            document=io.BytesIO(data),
            filename=filename,
            caption=(
                "🔐 Encrypted activity logs. Import this file in Britannica "
                "and enter your 6-digit PIN."
            ),
        )

    logger.info("Activity export sent: %s batches, %s part(s)", len(docs), total_parts)


async def _clear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if activity_logs_col is None:
        await update.effective_message.reply_text("❌ Database unavailable.")
        return

    args = [arg.lower() for arg in context.args if arg]
    date_filter = None
    if len(args) >= 2 and args[1] != "confirm":
        date_filter = args[1]
    confirmed = "confirm" in args

    query = {"batch_date": date_filter} if date_filter else {}
    count = await activity_logs_col.count_documents(query)
    if count == 0:
        await update.effective_message.reply_text("No activity logs to delete.")
        return

    if not confirmed:
        scope = f"for {date_filter}" if date_filter else "in total"
        hint = (
            f"/activity clear {date_filter} confirm"
            if date_filter
            else "/activity clear confirm"
        )
        await update.effective_message.reply_text(
            f"⚠️ This will delete {count} encrypted batch(es) {scope}.\n"
            f"Run <code>{hint}</code> to proceed.",
            parse_mode="HTML",
        )
        return

    await activity_logs_col.delete_many(query)
    if date_filter is None and activity_installs_col is not None:
        await activity_installs_col.delete_many({})
    await update.effective_message.reply_text(
        f"🗑️ Deleted {count} encrypted activity batch(es)."
    )


async def activity_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """`/activity` — summary, `/activity export [date]`, `/activity clear confirm`."""
    if not _is_admin(update) or update.effective_message is None:
        return

    args = [arg.lower() for arg in context.args if arg]
    if args and args[0] in ("export", "download", "file"):
        await _export(update, context)
    elif args and args[0] in ("clear", "delete"):
        await _clear(update, context)
    else:
        await update.effective_message.reply_text(
            await _summary_text(), parse_mode="HTML"
        )
