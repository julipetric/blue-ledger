"""The files that configure a deployment: dependencies, the local Supabase stack and provisioning."""

from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_the_serverless_requirements_include_httpx_which_the_account_deletion_calls_use():
    requirements = {re.split(r"[\[<>=]", line, maxsplit=1)[0].strip().lower()
                    for line in (ROOT / "api" / "requirements.txt").read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.startswith("#")}
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    declared = {re.split(r"[\[<>=;]", dependency, maxsplit=1)[0].strip().lower() for dependency in project}
    assert "httpx" in requirements and "httpx" in declared


def test_the_local_supabase_stack_matches_the_service():
    auth = tomllib.loads((ROOT / "supabase" / "config.toml").read_text(encoding="utf-8"))["auth"]
    assert auth["enable_anonymous_sign_ins"] is True
    assert auth["minimum_password_length"] == 12
    assert auth["mfa"]["totp"] == {"enroll_enabled": True, "verify_enabled": True}


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")
@pytest.mark.parametrize("password", ["", "short-password", "a" * 23, "a" * 24 + " ", "a" * 23 + "/"])
def test_provisioning_refuses_a_weak_or_unsafe_database_password_before_touching_anything(password):
    # The script runs with no PATH, so nothing past its password check can run: vercel, npx and uv
    # stay unreachable even if the check regressed. The shell is therefore started by absolute path.
    done = subprocess.run(
        [shutil.which("sh"), str(ROOT / "scripts" / "provision.sh"), "--no-deploy"], cwd=ROOT,
        capture_output=True, text=True, env={"PATH": "", "BL_API_DB_PASSWORD": password, "HOME": str(ROOT)})
    assert done.returncode == 1
    assert "BL_API_DB_PASSWORD" in done.stderr and "24" in done.stderr
