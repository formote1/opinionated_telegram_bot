import json
from datetime import datetime, timezone

from handlers.activity import _batch_obj


def test_batch_obj_serializes_new_fields():
    received = datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)
    batch = _batch_obj(
        {
            "install_id": "install",
            "batch_id": "batch",
            "batch_date": "2026-12-08",
            "payload": "cipher",
            "received_at": received,
        }
    )

    assert batch["batch_id"] == "batch"
    assert batch["received_at"] == received.isoformat()
    json.dumps(batch)
