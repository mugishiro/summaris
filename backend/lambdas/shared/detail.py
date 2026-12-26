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
                ":pending": "pending", ":id": request_id, ":failed": "failed",
                ":now": int(time.time()), ":reason": reason,
            },
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True
