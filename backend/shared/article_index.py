"""One visibility rule for the list, detail, migration and health checks."""
from __future__ import annotations

PUBLIC = "PUBLIC"


def visibility(row: dict, now: float) -> str:
    if not row.get("pk", "").removeprefix("SOURCE#") or not row.get("sk", "").removeprefix("ITEM#"):
        return "invalid"
    if row.get("expires_at") is not None and float(row["expires_at"]) <= now:
        return "expired"
    if (row.get("metrics") or {}).get("body_unavailable"):
        return "hidden"
    return "public"


def index_keys(created_at: int, item_id: str) -> dict[str, str]:
    # Ascending reads give newest acquisitions first, then ascending IDs
    # for articles acquired in the same second. Summary times never enter the key.
    return {"list_pk": PUBLIC, "list_sk": f"{9_999_999_999 - int(created_at):010d}#{item_id}"}


def can_restore(stored: dict, item: dict, now: float) -> bool:
    return bool(
        stored.get("metrics", {}).get("body_unavailable")
        and stored.get("expires_at", 0) > now
        and stored.get("link") == item.get("link")
    )
