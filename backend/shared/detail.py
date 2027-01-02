"""Conditional updates shared by the HTTP handler and the background worker."""
from __future__ import annotations

import time

from botocore.exceptions import ClientError


def mark_failed(table, key: dict, request_id: str, reason: str) -> bool:
    """A delayed failure must never overwrite the result of a newer attempt."""
    try:
        table.update_item(
            Key=key,
            UpdateExpression="SET detail_status = :failed, detail_failed_at = :now, detail_failure_reason = :reason",
            ConditionExpression="detail_status = :pending AND detail_request_id = :id",
            ExpressionAttributeValues={
                ":pending": "pending",
                ":id": request_id,
                ":failed": "failed",
                ":now": int(time.time()),
                ":reason": reason,
            },
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def pending_timed_out(row: dict, now: float, timeout: int) -> bool:
    if row.get("detail_status") != "pending":
        return False
    try:
        requested = float(row.get("detail_requested_at"))
    except (ValueError, TypeError):
        return True
    return timeout > 0 and requested + timeout <= now


def claim_request(table, raw_item: dict, attempt: str, requested_at: int) -> bool:
    """Replace a pending request only if the inspected snapshot is still current."""
    key = {"pk": raw_item["pk"], "sk": raw_item["sk"]}
    # Claim only the snapshot we inspected. Two callers may both observe
    # a timed-out request, but only one can replace its attempt ID.
    condition = ["attribute_exists(pk)"]
    values = {":pending": "pending", ":now": requested_at, ":attempt": attempt}
    for field in ("detail_status", "detail_request_id", "detail_requested_at", "detail_ready_at"):
        if field in raw_item:
            condition.append(f"{field} = :{field}")
            values[f":{field}"] = raw_item[field]
        else:
            condition.append(f"attribute_not_exists({field})")
    try:
        table.update_item(
            Key=key,
            UpdateExpression=(
                "SET detail_status = :pending, detail_requested_at = :now, detail_request_id = :attempt "
                "REMOVE detail_failed_at, detail_failure_reason, detail_started_at"
            ),
            ConditionExpression=" AND ".join(condition),
            ExpressionAttributeValues=values,
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    return True
