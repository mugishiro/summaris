import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from backend.package_lambdas import BACKEND, DEPLOYABLE, LAMBDAS


def test_only_active_functions_are_packaged():
    assert set(DEPLOYABLE) == {"monitor", "content_api", "dispatcher", "queue_worker", "summarizer"}
    assert set(DEPLOYABLE) == {p.parent.name for p in LAMBDAS.glob("*/handler.py")}


@pytest.mark.parametrize("name", DEPLOYABLE)
def test_lambda_package_is_self_contained(name, tmp_path):
    # Run from an extracted archive without the checkout or installed packages.
    with zipfile.ZipFile(BACKEND.parent / "dist" / f"{name}.zip") as archive:
        assert archive.read("handler.py") == (LAMBDAS / name / "handler.py").read_bytes()
        assert archive.read("sources.json") == (BACKEND.parent / "sources.json").read_bytes()
        for helper in (LAMBDAS / name).glob("*.py"):
            if helper.name != "handler.py":
                assert archive.read(f"backend/lambdas/{name}/{helper.name}") == helper.read_bytes()
        for directory in ("shared", "services"):
            included = name in {"queue_worker", "summarizer"} or directory == "shared"
            for source in (BACKEND / directory).glob("*.py"):
                member = f"backend/{directory}/{source.name}"
                if included:
                    assert archive.read(member) == source.read_bytes()
                else:
                    assert member not in archive.namelist()
        archive.extractall(tmp_path)

    env = {**os.environ, "PYTHONPATH": "",
           "AWS_EC2_METADATA_DISABLED": "true", "AWS_ACCESS_KEY_ID": "testing",
           "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "ap-northeast-1"}
    subprocess.run(
        [sys.executable, "-S", "-c", "from handler import lambda_handler; assert callable(lambda_handler)"],
        cwd=tmp_path, env=env, check=True, timeout=30,
    )
