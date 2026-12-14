"""The CI verdict and saved evidence must agree, including incomplete evaluations."""

import json

import pytest

from app import agent as agent_module
from app import gate


@pytest.fixture
def isolated_gate(monkeypatch):
    """Use a deterministic gate; these tests never contact a model provider."""
    monkeypatch.setattr(gate, "fingerprint", lambda *args: {"model": "fake", "instructions_sha": "abc", "eval_set": "fixture v1"})
    monkeypatch.setattr(gate, "git_info", lambda: ("test-commit", False))
    monkeypatch.setattr(gate, "load_baseline", lambda: None)
    monkeypatch.setattr(gate, "stage0", lambda *args: True)
    monkeypatch.setattr(gate, "load_cases", lambda *args: [{"id": "fixture", "question": "test", "expect_lecture": 2}])
    monkeypatch.setattr(agent_module, "build_model", lambda: object())


def case_result(passed):
    checks = {name: True for name in gate.CHECK_NAMES}
    checks["citation"] = passed
    return {
        "id": "fixture", "question": "test", "answer": "test",
        "checks": checks, "passed": passed, "search_errors": [],
        "retrieved": [(2, 52)], "searches": 1, "requests": 2,
        "input_tokens": 100, "output_tokens": 20, "cost_usd": None,
        "latency_sec": 0.01, "model_version": "fake-version",
    }


def test_stage0_success_is_not_recorded_as_stage1_validation(tmp_path, isolated_gate):
    output = tmp_path / "stage0.json"
    assert gate.main(["--no-record", "--stage", "0", "--output", str(output)]) == 0
    report = json.loads(output.read_text())
    assert report["status"] == "pass"
    assert report["stage"] == "stage0"
    assert report["stage1_completed"] is False
    assert report["rounds"] == []


def test_missing_key_is_an_environment_error_not_a_quality_failure(tmp_path, isolated_gate, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    output = tmp_path / "missing-key.json"
    assert gate.main(["--no-record", "--output", str(output)]) == 2
    report = json.loads(output.read_text())
    assert report["status"] == "error"
    assert report["error_type"] == "missing_api_key"
    assert report["stage1_completed"] is False
    assert report["rounds"] == []


@pytest.mark.parametrize("passed,expected", [(True, 0), (False, 1)])
def test_completed_evaluation_preserves_its_verdict(tmp_path, isolated_gate, monkeypatch, passed, expected):
    monkeypatch.setenv("GEMINI_API_KEY", "unit-test-placeholder-not-a-key")
    monkeypatch.setattr(gate, "run_case_with_retry", lambda *args: case_result(passed))
    output = tmp_path / "result.json"
    assert gate.main(["--no-record", "--repeat", "3", "--output", str(output)]) == expected
    report = json.loads(output.read_text())
    assert report["exit_code"] == expected
    assert report["status"] == ("pass" if passed else "fail")
    assert report["stage1_completed"] is True
    assert report["completed_cases"] == 3
    assert report["metrics"]["pass_rate"] == float(passed)
    assert report["model_versions"] == ["fake-version"]
    assert "unit-test-placeholder-not-a-key" not in output.read_text()


def test_stage0_failure_prevents_generation(tmp_path, isolated_gate, monkeypatch):
    monkeypatch.setattr(gate, "stage0", lambda *args: False)
    def unexpected(*args):
        pytest.fail("Stage 1 must not start after Stage 0 fails")
    monkeypatch.setattr(gate, "run_case_with_retry", unexpected)
    output = tmp_path / "stage0-failure.json"
    assert gate.main(["--no-record", "--output", str(output)]) == 1
    report = json.loads(output.read_text())
    assert report["stage"] == "stage0"
    assert report["exit_code"] == 1
    assert report["stage1_completed"] is False


def test_empty_evaluation_set_cannot_pass(tmp_path, isolated_gate, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "unit-test-placeholder-not-a-key")
    monkeypatch.setattr(gate, "load_cases", lambda *args: [])
    output = tmp_path / "empty.json"
    assert gate.main(["--no-record", "--output", str(output)]) == 2
    report = json.loads(output.read_text())
    assert report["status"] == "error"
    assert report["error_type"] == "empty_eval_set"
    assert report["stage1_completed"] is False


def test_api_error_keeps_partial_results_without_claiming_completion(tmp_path, isolated_gate, monkeypatch, capsys):
    from pydantic_ai.exceptions import ModelHTTPError

    monkeypatch.setenv("GEMINI_API_KEY", "unit-test-placeholder-not-a-key")
    results = iter([case_result(True), ModelHTTPError(429, "fake", {"detail": "private-error-body"})])
    def run(*args):
        result = next(results)
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(gate, "run_case_with_retry", run)
    output = tmp_path / "interrupted.json"
    assert gate.main(["--no-record", "--repeat", "2", "--output", str(output)]) == 2
    report = json.loads(output.read_text())
    assert report["error_type"] == "api_error"
    assert report["api_status_code"] == 429
    assert report["completed_cases"] == 1
    assert report["requested_cases"] == 2
    assert report["stage1_completed"] is False
    assert "private-error-body" not in output.read_text() + capsys.readouterr().out


def test_stage0_does_not_inherit_provider_keys(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("GEMINI_API_KEY", "do-not-forward-to-stage0")
    monkeypatch.setenv("GOOGLE_API_KEY", "do-not-forward-to-stage0-either")
    def fake_subprocess(*args, **kwargs):
        assert "GEMINI_API_KEY" not in kwargs["env"]
        assert "GOOGLE_API_KEY" not in kwargs["env"]
        return SimpleNamespace(stdout="tests passed", stderr="", returncode=0)
    monkeypatch.setattr(gate.subprocess, "run", fake_subprocess)
    assert gate.stage0({}, None)


def test_model_initialization_error_is_saved_as_unvalidated(tmp_path, isolated_gate, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "unit-test-placeholder-not-a-key")
    def unavailable_model():
        raise ValueError("private-initialization-details")
    monkeypatch.setattr(agent_module, "build_model", unavailable_model)
    output = tmp_path / "initialization.json"
    assert gate.main(["--no-record", "--output", str(output)]) == 2
    report = json.loads(output.read_text())
    assert report["status"] == "error"
    assert report["stage1_completed"] is False
    assert report["exception_type"] == "ValueError"
    assert "private-initialization-details" not in output.read_text() + capsys.readouterr().out


@pytest.mark.parametrize("repeat", ["0", "-1"])
def test_nonpositive_repeat_is_rejected(repeat):
    with pytest.raises(SystemExit) as caught:
        gate.main(["--no-record", "--repeat", repeat])
    assert caught.value.code == 2
