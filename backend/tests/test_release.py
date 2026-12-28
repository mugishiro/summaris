"""Exercise the same scripts as Actions without GitHub or AWS credentials."""

import os
from pathlib import Path
import subprocess
import zipfile

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.fixture
def runner(tmp_path):
    def stub(name, commands):
        executable = tmp_path / name
        executable.write_text("#!/bin/bash\nset -eu\necho \"" + name + " $*\" >> calls\n" + commands)
        executable.chmod(0o755)

    stub("gh", r'''
case "$2" in
  */git/ref/heads/main) echo "${HEAD_SHA:-$GITHUB_SHA}" ;;
  */actions/workflows/*)
    result=success
    if [[ "$2" == *"${FAIL_WORKFLOW:-none}"* ]]; then result=failure; fi
    echo "{\"id\":42,\"head_sha\":\"$GITHUB_SHA\",\"head_branch\":\"main\",\"event\":\"push\",\"status\":\"completed\",\"conclusion\":\"$result\"}" ;;
  *) exit 1 ;;
esac
''')
    stub("aws", r'''
case "$1 $2" in
  'sts get-caller-identity') echo arn:aws:sts::123456789012:assumed-role/prod-news-github-deploy/summaris-1 ;;
  'iam list-role-tags') echo '{"Tags":[{"Key":"DistributionId","Value":"EXAMPLE"},{"Key":"SiteDomain","Value":"test.cloudfront.net"}]}' ;;
  'lambda get-function-configuration')
    if [[ "$6" == CodeSha256 ]]; then
      [[ -z "${MISMATCH:-}" ]] || exit 1
      openssl dgst -sha256 -binary dist/monitor.zip | openssl base64 -A
    else
      echo '["previous","rev","Active","Successful"]'
    fi ;;
  'lambda update-function-code'|'lambda wait'|'s3 ls'|'s3 sync'|'s3 cp'|'cloudfront wait') ;;
  'cloudfront create-invalidation') echo I123 ;;
  *) exit 1 ;;
esac
''')
    stub("curl", r'''
if [[ "$*" == *"/api/clusters?"* ]]; then
  echo '{"clusters":[{"id":"test"}]}'
else
  cat dist/frontend/index.html
fi
''')
    (tmp_path / "dist/frontend/_next/static").mkdir(parents=True)
    (tmp_path / "dist/frontend/index.html").write_text("site")
    for name in ("queue_worker", "dispatcher", "content_api", "summarizer", "monitor"):
        with zipfile.ZipFile(tmp_path / f"dist/{name}.zip", "w") as package:
            package.writestr(zipfile.ZipInfo("handler.py"), "pass")

    def run(script, *args, success=True, **extra):
        calls = tmp_path / "calls"
        calls.write_text("")
        env = dict(PATH=f"{tmp_path}:{os.environ['PATH']}", GITHUB_REPOSITORY="mugishiro/summaris",
                   GITHUB_SHA="a" * 40, GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REF="refs/heads/main",
                   GITHUB_OUTPUT=str(tmp_path / "outputs"), AWS_REGION="ap-northeast-1")
        result = subprocess.run(["bash", SCRIPTS / script, *args], cwd=tmp_path, env={**env, **extra},
                                timeout=45, text=True, capture_output=True)
        assert (result.returncode == 0) == success, result.stderr + result.stdout
        return calls.read_text()

    return run


def test_only_current_green_main_push_is_eligible(runner, tmp_path):
    runner("release-checks.sh")
    assert (tmp_path / "outputs").read_text() == "run_id=42\n"
    for change in (dict(HEAD_SHA="b" * 40), dict(FAIL_WORKFLOW="ci.yml"),
                   dict(FAIL_WORKFLOW="secret-scan.yml"), dict(EXPECTED_RUN="999"),
                   dict(GITHUB_REF="refs/heads/dev"), dict(GITHUB_EVENT_NAME="pull_request")):
        runner("release-checks.sh", success=False, **change)


def test_check_is_read_only_and_frontend_publishes_html_last(runner):
    preview = runner("publish.sh", "check")
    assert "get-function-configuration" in preview
    for command in ("s3 cp", "s3 sync", "update-function-code", "create-invalidation"):
        assert command not in preview
    release = runner("publish.sh", "frontend")
    assert "aws lambda" not in release and "--delete" not in release
    assert release.index("s3 sync") < release.index("cp dist/frontend/index.html") < release.index("create-invalidation")
    assert "wait invalidation-completed" in release


def test_backend_stops_on_failure_and_checks_every_zip_before_writing(runner, tmp_path):
    release = runner("publish.sh", "backend")
    assert release.count("update-function-code") == release.count("--revision-id rev") == 5
    assert "s3 cp" not in release
    stopped = runner("publish.sh", "all", success=False, MISMATCH="1")
    assert stopped.count("update-function-code") == 1 and "s3 sync" not in stopped
    (tmp_path / "dist/monitor.zip").unlink()
    calls = runner("publish.sh", "all", success=False)
    assert "update-function-code" not in calls and "s3 sync" not in calls
