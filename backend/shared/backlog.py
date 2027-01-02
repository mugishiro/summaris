"""Store overflow articles individually so a feed can exceed one DynamoDB item."""
from datetime import datetime

from boto3.dynamodb.conditions import Key

MAX_AGE_SECONDS = 48 * 3600


def _key(source_id, article_id):
    return {"pk": f"SOURCE#{source_id}", "sk": f"DEFERRED#{article_id}"}


def load_deferred(table, source_id, now):
    if table is None:
        return {}
    args = {
        "KeyConditionExpression": Key("pk").eq(f"SOURCE#{source_id}")
        & Key("sk").begins_with("DEFERRED#"),
        "ConsistentRead": True,
    }
    rows = []
    while True:
        page = table.query(**args)
        for row in page["Items"]:
            if row["expires_at"] > now:
                rows.append(row)
        if not page.get("LastEvaluatedKey"):
            break
        args["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    # DynamoDB returns rows by ID. Send the oldest batch first, in its original order.
    rows.sort(key=lambda row: (row["queued_at"], row["position"]))
    pending = {}
    for row in rows:
        article = row["article"]
        pending[article["id"]] = article
    return pending


def defer(table, source_id, overflow, pending, now):
    # Save the feed excerpt along with the link. Repeated sightings must not
    # move the original deadline or place the same entry at the end again.
    if table is None:
        return
    with table.batch_writer() as writer:
        for position, item in enumerate(overflow):
            if item["id"] in pending:
                continue
            published = item.get("published_at")
            start = (
                min(now, int(datetime.fromisoformat(published).timestamp())) if published else now
            )
            writer.put_item(
                Item={
                    **_key(source_id, item["id"]),
                    "article": item,
                    "queued_at": now,
                    "position": position,
                    "expires_at": start + MAX_AGE_SECONDS,
                }
            )


def acknowledge(table, source_id, completed):
    # Only remove our temporary keys once SQS accepted the item or a strongly
    # consistent read confirmed that it is already stored.
    if table is None or not completed:
        return
    with table.batch_writer() as writer:
        for item_id in completed:
            writer.delete_item(Key=_key(source_id, item_id))
