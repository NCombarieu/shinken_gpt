"""The CI runs only code and tools whose version is known."""

import re
from pathlib import Path

import pytest

WORKFLOWS = sorted((Path(__file__).resolve().parents[1] / ".github" / "workflows").glob("*.y*ml"))


def test_there_is_a_workflow():
    assert WORKFLOWS


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
class TestWorkflow:

    def test_actions_are_given_by_commit(self, workflow):
        # The owner of an action, or a thief of the account, can move a tag
        used = re.findall(r"uses:\s*(.*)", workflow.read_text(encoding="utf-8"))
        assert [action for action in used
                if not re.fullmatch(r"[\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+", action)] == []
        # One version of each action
        versions = {action.partition("@")[0]: action for action in used}
        assert set(used) == set(versions.values())

    def test_token_is_read_only(self, workflow):
        text = workflow.read_text(encoding="utf-8")
        assert re.findall(r"permissions:\n((?: +\S.*\n)+)", text) == ["  contents: read\n"]
        checkouts = re.findall(r"uses: actions/checkout@.*\n(?: +with:\n +(.*))?", text)
        assert set(checkouts) == {"persist-credentials: false"}

    def test_tools_of_the_lint_job_have_a_version(self, workflow):
        text = workflow.read_text(encoding="utf-8")
        for tool in ("ruff", "mypy", "uv"):
            assert re.search(r"pip install .*\b%s==\d" % tool, text), tool
