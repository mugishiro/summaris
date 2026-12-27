import zipfile
from pathlib import Path

import pytest

from backend.package_lambdas import DEPLOYABLE

REQUIRED_SHARED_FILES = {
    "monitor": {"handler.py"},
    "dispatcher": {"shared/feeds.py", "shared/backlog.py"},
    "queue_worker": {
        "collector.py", "postprocess.py", "shared/feeds.py", "shared/exceptions.py",
        "shared/detail.py", "shared/headlines.py", "shared/cloudflare.py",
    },
    "content_api": {"shared/detail.py", "shared/feeds.py"},
    "summarizer": {"shared/cloudflare.py"},
}


def test_only_active_functions_are_packaged():
    assert set(DEPLOYABLE) == set(REQUIRED_SHARED_FILES)


@pytest.mark.parametrize("package", sorted(REQUIRED_SHARED_FILES.keys()))
def test_lambda_packages_include_shared_helpers(package: str) -> None:
    zip_path = Path("dist") / f"{package}.zip"
    assert zip_path.exists(), f"Missing Lambda package: {zip_path}. Run the packaging step before tests."

    with zipfile.ZipFile(zip_path) as archive:
        contents = set(archive.namelist())

    missing = REQUIRED_SHARED_FILES[package] - contents
    assert not missing, f"{zip_path} is missing required files: {sorted(missing)}"
