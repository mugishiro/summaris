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
