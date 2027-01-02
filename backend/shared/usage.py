"""Atomically reserve one paid attempt per UTC day across all Lambda instances."""
import time


def reserve_attempt(table, operation: str, limit: int) -> None:
    now = int(time.time())
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    table.update_item(
        Key={"pk": f"USAGE#{operation}", "sk": day},
        UpdateExpression="SET expires_at = :expires ADD #count :one",
        ConditionExpression="attribute_not_exists(#count) OR #count < :limit",
        ExpressionAttributeNames={"#count": "count"},
        ExpressionAttributeValues={":expires": now + 172800, ":one": 1, ":limit": limit},
    )
