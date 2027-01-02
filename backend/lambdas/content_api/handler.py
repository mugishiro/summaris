"""
Content API Lambda.

Exposes lightweight REST endpoints for cluster summaries:
- GET /clusters
- GET /clusters/{id}
- GET /clusters/{id}/summaries
- POST /clusters/{id}/summaries (starts Summarizer asynchronously)

This function is intended to run behind an API Gateway HTTP API using the
payload format version 2.0. Responses include CORS headers so that they can
be consumed from the Amplify/CloudFront hosted frontend.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import BotoCoreError, ClientError

from backend.shared.article_index import PUBLIC
from backend.shared.config import optional_int
from backend.lambdas.content_api.presentation import (
    compact_article,
    epoch_seconds,
    format_epoch,
    public_article,
)
from backend.shared.feeds import source_metadata
from backend.shared.detail import claim_request, mark_failed

LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)


SUMMARY_TABLE_NAME = os.getenv("SUMMARY_TABLE_NAME", "")
ARTICLE_INDEX_NAME = os.getenv("ARTICLE_INDEX_NAME")
DEFAULT_LIMIT = optional_int("API_CLUSTER_LIMIT", 0)  # 0 or negative => unlimited
ALERT_TOPIC_ARN = (os.getenv("ALERT_TOPIC_ARN") or "").strip()

DYNAMODB = boto3.resource("dynamodb")
LAMBDA_CLIENT: Optional[Any] = None
SNS_CLIENT = boto3.client("sns") if ALERT_TOPIC_ARN else None


def handle(event: dict, _context) -> dict:
    context = event.get("requestContext") or {}
    http = context.get("http") or {}
    method = http.get("method", "GET").upper()
    path = http.get("path") or event.get("rawPath") or "/"
    LOGGER.info("Received request method=%s path=%s", method, path)
    if method not in {"GET", "POST"}:
        return _response(405, {"message": "Method not allowed"})

    parts = [segment for segment in path.split("/") if segment]
    if parts and parts[0] == context.get("stage"):
        parts = parts[1:]

    match parts:
        case [] | ["clusters"]:
            return list_response(event.get("queryStringParameters") or {}, cache=method == "GET")
        case ["clusters", cluster_id, "summaries" | "detail"] if method == "POST":
            return _handle_detail_request(cluster_id)
        case ["clusters", cluster_id] | ["clusters", cluster_id, "summaries" | "detail"]:
            return article_response(cluster_id)
        case _:
            return _response(404, {"message": "Not Found"})


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    if isinstance(event, str):
        event = json.loads(event)
    return handle(event, context)


def _table():
    if not SUMMARY_TABLE_NAME:
        raise RuntimeError("SUMMARY_TABLE_NAME environment variable must be set")
    return DYNAMODB.Table(SUMMARY_TABLE_NAME)


def _publish_alert(message: str, *, subject: str = "Detail generation failure") -> None:
    if not ALERT_TOPIC_ARN or SNS_CLIENT is None:
        return
    try:
        SNS_CLIENT.publish(
            TopicArn=ALERT_TOPIC_ARN,
            Subject=subject[:100],
            Message=message,
        )
    except (ClientError, BotoCoreError) as exc:
        LOGGER.warning("Failed to publish alert: %s", exc)


def _list_clusters(limit: int) -> List[Dict[str, Any]]:
    table = _table()
    items: List[Dict[str, Any]] = []
    params: Dict[str, Any] = {}
    if ARTICLE_INDEX_NAME:
        params.update(
            IndexName=ARTICLE_INDEX_NAME,
            KeyConditionExpression=Key("list_pk").eq(PUBLIC),
            FilterExpression=Attr("expires_at").not_exists()
            | Attr("expires_at").gt(int(time.time())),
        )
    while True:
        if ARTICLE_INDEX_NAME:
            if limit > 0:
                params["Limit"] = limit - len(items)
            response = table.query(**params)
        else:
            # Existing deployments can keep serving the list during the backfill.
            response = table.scan(**params)
        for record in response.get("Items", []):
            cluster = public_article(record)
            if cluster:
                items.append(cluster)
        # TTL deletion is asynchronous. Expired rows do not consume the limit.
        if ARTICLE_INDEX_NAME and 0 < limit <= len(items):
            return items
        if not response.get("LastEvaluatedKey"):
            break
        params["ExclusiveStartKey"] = response["LastEvaluatedKey"]

    if ARTICLE_INDEX_NAME:
        return items
    # Summary requests change updatedAt. Break ties between simultaneous
    # arrivals using the same immutable ID order as the frontend.
    items.sort(key=lambda item: item["id"])
    items.sort(key=lambda item: item["createdAt"], reverse=True)
    return items[:limit] if limit > 0 else items


def _find_cluster_record(
    cluster_id: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    # Dispatcher IDs end in a URL digest. Source names can contain hyphens.
    match = re.fullmatch(r"([a-zA-Z0-9_-]+)-[0-9a-f]{32}", cluster_id)
    if not match:
        return None, None
    record = (
        _table()
        .get_item(
            Key={"pk": f"SOURCE#{match.group(1)}", "sk": f"ITEM#{cluster_id}"},
            ConsistentRead=True,
        )
        .get("Item")
    )
    if not record:
        return None, None
    return public_article(record), record


def _load_cluster_by_id(cluster_id: str) -> Optional[Dict[str, Any]]:
    cluster, _ = _find_cluster_record(cluster_id)
    return cluster


def _get_summarizer_client() -> Tuple[Optional[str], Optional[Any]]:
    """Return the Summarizer Lambda ARN and cached boto3 client."""
    global LAMBDA_CLIENT  # pylint: disable=global-statement

    summarizer_arn = (os.getenv("SUMMARIZER_LAMBDA_ARN") or "").strip()
    if not summarizer_arn:
        return None, None

    if LAMBDA_CLIENT is None:
        try:
            LAMBDA_CLIENT = boto3.client("lambda")
        except Exception as exc:  # pylint: disable=broad-except
            LOGGER.error("Failed to create Lambda client for Summarizer: %s", exc)
            return None, None

    return summarizer_arn, LAMBDA_CLIENT


def _start_detail_generation(
    cluster: Dict[str, Any],
    raw_item: Dict[str, Any],
    *,
    summarizer_arn: str,
    lambda_client: Any,
) -> Tuple[bool, Optional[str]]:
    if not summarizer_arn or not lambda_client:
        raise RuntimeError("Summarizer Lambda ARN is not configured")

    source_id = raw_item["pk"].removeprefix("SOURCE#")
    if not source_id:
        raise RuntimeError("Unable to determine source id for cluster detail generation")

    metadata = source_metadata(source_id)
    feed_url = metadata.get("feed_url") or metadata.get("url")
    table = _table()
    requested_at = int(time.time())

    attempt = uuid.uuid4().hex
    key = {"pk": raw_item["pk"], "sk": raw_item["sk"]}
    if not claim_request(table, raw_item, attempt, requested_at):
        return False, None

    # Summarizer reads the current article when it claims the attempt.
    execution_input = {
        "source": {"id": source_id},
        "endpoint": {"url": feed_url},
        "item": {"id": cluster["id"]},
        "request_context": {"reason": "detail", "request_id": attempt},
    }

    try:
        response = lambda_client.invoke(
            FunctionName=summarizer_arn,
            InvocationType="Event",
            Payload=json.dumps(execution_input, ensure_ascii=False).encode("utf-8"),
        )
        if response.get("StatusCode") != 202:
            raise RuntimeError("Summarizer did not accept the request")
    except (ClientError, BotoCoreError, RuntimeError) as exc:
        if mark_failed(table, key, attempt, "summarizer_invoke_failed"):
            _publish_alert(f"Failed to invoke Summarizer for {cluster['id']}")
        LOGGER.exception(
            "Failed to invoke Summarizer Lambda for cluster %s: %s", cluster["id"], exc
        )
        raise

    cluster.update(
        detailStatus="pending",
        detailRequestedAt=format_epoch(requested_at),
        detailFailedAt=None,
        detailFailureReason=None,
        summaryLong="",
    )
    request_id = (response.get("ResponseMetadata") or {}).get("RequestId")
    return True, request_id


def _response(status_code: int, body: Any, *, cache_list: bool = False) -> Dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Cache-Control": "public, max-age=0, s-maxage=30" if cache_list else "no-store",
        },
        "body": json.dumps(body, ensure_ascii=False, separators=(",", ":")),
    }


def _handle_detail_request(cluster_id: str) -> Dict[str, Any]:
    try:
        cluster, record = _find_cluster_record(cluster_id)
    except Exception as exc:  # pylint: disable=broad-except
        LOGGER.exception("Failed to load cluster %s for detail request: %s", cluster_id, exc)
        return _response(500, {"message": "Failed to load cluster"})

    if not cluster or record is None:
        return _response(404, {"message": "Cluster not found"})

    status = cluster["detailStatus"]
    if status in {"ready", "pending"}:
        return _response(
            200 if status == "ready" else 202,
            {
                "status": status,
                "detailStatus": status,
                "cluster": cluster,
            },
        )

    if status == "failed":
        failed_at = epoch_seconds(record.get("detail_failed_at")) or 0
        retry_at = failed_at + 30
        if cluster["detailFailureReason"] == "daily_limit":
            retry_at = (int(failed_at) // 86400 + 1) * 86400
        if time.time() < retry_at:
            return _response(
                200, {"status": "failed", "detailStatus": "failed", "cluster": cluster}
            )

    summarizer_arn, lambda_client = _get_summarizer_client()
    if not summarizer_arn or not lambda_client:
        return _response(500, {"message": "Detail generation pipeline is not configured"})
    try:
        started, invocation_request_id = _start_detail_generation(
            cluster,
            record,
            summarizer_arn=summarizer_arn,
            lambda_client=lambda_client,
        )
        if not started:
            # A concurrent request claimed or completed the job.
            current = _load_cluster_by_id(cluster_id)
            if not current:
                return _response(404, {"message": "Cluster not found"})
            state = current["detailStatus"]
            return _response(
                202 if state == "pending" else 200,
                {
                    "status": state,
                    "detailStatus": state,
                    "cluster": current,
                },
            )
    except (RuntimeError, ClientError, BotoCoreError):
        LOGGER.exception("Failed to start detail generation for cluster %s", cluster_id)
        return _response(500, {"message": "Failed to start detail generation"})

    return _response(
        202,
        {
            "status": "refreshing" if status == "stale" else "started",
            # Keep the existing HTTP field for clients that trace asynchronous calls.
            "detailStatus": "pending",
            "cluster": cluster,
            "workerRequestId": invocation_request_id,
        },
    )


def list_response(query: dict, *, cache: bool) -> dict:
    try:
        limit = int(query.get("limit") or DEFAULT_LIMIT)
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    try:
        clusters = _list_clusters(limit)
    except Exception:
        LOGGER.exception("Failed to load clusters")
        return _response(500, {"message": "Failed to load clusters"})
    if query.get("view") == "compact":
        clusters = [compact_article(item) for item in clusters]
    return _response(200, {"clusters": clusters}, cache_list=cache)


def article_response(cluster_id: str) -> dict:
    try:
        cluster = _load_cluster_by_id(cluster_id)
    except Exception:
        LOGGER.exception("Failed to load cluster %s", cluster_id)
        return _response(500, {"message": "Failed to load cluster"})
    if not cluster:
        return _response(404, {"message": "Cluster not found"})
    return _response(200, {"cluster": cluster})
