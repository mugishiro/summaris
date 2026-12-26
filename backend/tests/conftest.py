"""
Test-wide configuration and shared fixtures.

Ensures the repository root (and Lambda packages) are importable without
duplicated sys.path tweaks inside each test module.
"""
from __future__ import annotations

import os
import pathlib
import sys


# Tests stub AWS calls; importing handlers must not require local credentials or IMDS.
for key, value in {
    "AWS_DEFAULT_REGION": "ap-northeast-1",
    "AWS_ACCESS_KEY_ID": "testing",
    "AWS_SECRET_ACCESS_KEY": "testing",
    "AWS_EC2_METADATA_DISABLED": "true",
}.items():
    os.environ.setdefault(key, value)


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
LAMBDA_ROOT = REPO_ROOT / "backend" / "lambdas"

for target in (REPO_ROOT, LAMBDA_ROOT):
    target_str = str(target)
    if target_str not in sys.path:
        sys.path.insert(0, target_str)


import pytest


@pytest.fixture
def news_db(monkeypatch):
    import boto3
    from moto import mock_aws
    from backend.lambdas.content_api import handler as api
    from backend.lambdas.dispatcher import handler as dispatcher
    from backend.lambdas.postprocess import handler as postprocess

    with mock_aws():
        db = boto3.resource("dynamodb", region_name="ap-northeast-1")
        for name in ("news-test", "news-status"):
            db.create_table(
                TableName=name,
                AttributeDefinitions=[{"AttributeName": field, "AttributeType": "S"} for field in ("pk", "sk")],
                KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                BillingMode="PAY_PER_REQUEST",
            )
        table = db.Table("news-test")
        monkeypatch.setattr(postprocess, "dynamodb", db)
        monkeypatch.setattr(postprocess, "TABLE_NAME", table.name)
        monkeypatch.setattr(postprocess, "SOURCE_STATUS_TABLE", "news-status")
        monkeypatch.setattr(postprocess, "ENABLE_TITLE_TRANSLATION", False)
        monkeypatch.setattr(postprocess, "ENABLE_SUMMARY_TRANSLATION", False)
        monkeypatch.setattr(postprocess, "RAW_BUCKET", None)
        monkeypatch.setattr(api, "DYNAMODB", db)
        monkeypatch.setattr(api, "SUMMARY_TABLE_NAME", table.name)
        monkeypatch.setattr(dispatcher, "dynamodb", db)
        monkeypatch.setattr(dispatcher, "summary_table", table)
        monkeypatch.setattr(dispatcher, "SUMMARY_TABLE_NAME", table.name)
        monkeypatch.setattr(dispatcher, "status_table", db.Table("news-status"))
        yield table
