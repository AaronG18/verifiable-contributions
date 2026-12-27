"""Policy paths must fail closed on every platform (2026-12-27 review).

Reproduced locally on Windows before the fix:

* ``Config.load(b'working_directory = "/"\\n')`` returned
  ``working_directory == ""``. The old check stripped one trailing slash and
  then skipped validation on the now-empty string, so a leading-slash path
  silently became "repository root" instead of being rejected.
* ``Config.load(b'test_paths = ["/tests"]\\n')`` succeeded, and
  ``_safe_relative("/tests")`` returned ``\\tests`` because
  ``Path("/tests").is_absolute()`` is False on Windows. In
  ``_overlay_test_paths``, ``base / "\\tests"`` resolves to the root of the
  current drive, i.e. OUTSIDE the temporary replay tree, where the next step
  is ``shutil.rmtree``.
* ``vrc validate`` therefore reported such a policy as valid, breaking its
  whole point (catch a broken policy before the PR is opened).

Also pins two real log/corpus facts from the same review session.
"""

from __future__ import annotations

import pytest

from vrc.classification import KIND_ENVIRONMENT, classify_failure
from vrc.cli import main
from vrc.config import Config, ConfigError
from vrc.replay import _overlay_test_paths, _safe_relative


def _policy(text: str) -> bytes:
    return ('command = ["python", "-m", "pytest", "-q"]\n' + text + "\n").encode("utf-8")


@pytest.mark.parametrize(
    "bad",
    ["/", "//", "/etc", "C:/repo", "C:\\repo", "a//b", "a/./b", "a/../b", "../outside"],
)
def test_working_directory_rejects_absolute_and_ambiguous_paths(bad: str) -> None:
    with pytest.raises(ConfigError, match="working_directory"):
        Config.load(_policy(f'working_directory = "{bad}"'))


@pytest.mark.parametrize("good", ["", "svc", "libs/langgraph", "svc/tests/"])
def test_working_directory_accepts_normal_relative_paths(good: str) -> None:
    config = Config.load(_policy(f'working_directory = "{good}"'))
    assert config.working_directory == good.strip("/")


@pytest.mark.parametrize(
    "bad",
    ["/tests", "//server/share/tests", "C:/tests", "C:\\tests", "tests/../src", "tests/./unit"],
)
def test_test_paths_reject_paths_that_escape_the_tree(bad: str) -> None:
    with pytest.raises(ConfigError, match="test_paths"):
        Config.load(_policy(f'test_paths = ["{bad}"]'))


@pytest.mark.parametrize("good", ["tests/", "svc/tests", "**/*_test.go", "tests/test_*.py"])
def test_test_paths_accept_normal_and_glob_paths(good: str) -> None:
    config = Config.load(_policy(f'test_paths = ["{good}"]'))
    assert config.test_paths == (good.rstrip("/"),)


def test_safe_relative_rejects_a_drive_less_rooted_path() -> None:
    with pytest.raises(ConfigError, match="unsafe path"):
        _safe_relative("/tests")


def test_overlay_refuses_an_escaping_path_before_deleting_anything(tmp_path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    base.mkdir()
    head.mkdir()
    (base / "tests").mkdir()
    keep = base / "tests" / "keep.py"
    keep.write_text("keep", encoding="utf-8")

    with pytest.raises(ConfigError, match="unsafe path"):
        _overlay_test_paths(base, head, ("/tests",))

    assert keep.read_text(encoding="utf-8") == "keep"


def test_validate_rejects_an_escaping_policy_before_a_pr(tmp_path, capsys) -> None:
    (tmp_path / "tests").mkdir()
    policy = tmp_path / ".vrc.toml"
    policy.write_text(
        'command = ["python", "-m", "pytest", "-q"]\ntest_paths = ["/tests"]\n',
        encoding="utf-8",
    )

    assert main(["validate", str(policy), "--repo", str(tmp_path)]) == 2
    assert "INVALID policy" in capsys.readouterr().err


# A real collection error from the same session: an optional dependency of the
# SQLite store was missing. It must be classified as environment, never as an
# assertion, or a receipt could claim a false VERIFIED.
REAL_COLLECTION_ERROR = (
    "ERROR tests/test_production_integration.py\n"
    "E   ModuleNotFoundError: No module named 'meteorjson'\n"
    "!!! Interrupted: 1 error during collection !!!"
)


def test_real_collection_error_is_not_assertion_evidence() -> None:
    kind, evidence = classify_failure(1, REAL_COLLECTION_ERROR, "", timed_out=False)

    assert kind == KIND_ENVIRONMENT
    assert "meteorjson" in evidence
