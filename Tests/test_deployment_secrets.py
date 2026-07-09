"""Tests for Utils/deployment_secrets.py"""

from Utils.deployment_secrets import apply_deployment_secrets, reset_session_secrets


def test_redacted_placeholder_replaced():
    reset_session_secrets()
    profile = {"file_contents": {"/opt/.env": "TOKEN=REDACTED_github_pat_cicd\n"}}
    result = apply_deployment_secrets(profile)
    value = result["file_contents"]["/opt/.env"]
    assert "REDACTED_" not in value
    assert "ghp_" in value


def test_brace_placeholder_replaced():
    reset_session_secrets()
    profile = {"file_contents": {"/x": "key={{LURE_AWS_ACCESS_KEY_ID}}\n"}}
    result = apply_deployment_secrets(profile)
    assert "{{LURE_" not in result["file_contents"]["/x"]
    assert "AKIA" in result["file_contents"]["/x"]
