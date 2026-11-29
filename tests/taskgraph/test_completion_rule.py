"""``--completion-rule``: an optional "# When you are done" section in worker prompts.

Off (the default), every prompt is byte for byte what it was before the
option existed: ``completion_rule_golden.json`` holds those prompts, made by
``completion_rule_cases.py`` with the earlier code. On, a prompt is the same
plus exactly that one section, after the rules.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from aqours_code.taskgraph import team as team_module
from aqours_code.taskgraph.cli import main
from aqours_code.taskgraph.coordinator import RunOptions, run_graph
from aqours_code.taskgraph.prompting import COMPLETION_RULE, SANDBOX_NOTE
from aqours_code.taskgraph.single import single_graph
from aqours_code.taskgraph.team import LEAD_PLAN, LEAD_WRAPUP, WORKSPACE_RULES
from aqours_code.taskgraph.workers import CommandWorker
from completion_rule_cases import all_cases

GOLDEN = Path(__file__).with_name("completion_rule_golden.json")

# The section as it was asked for, word for word.
EXPECTED_SECTION = """
# When you are done

Your work is done when every item of the request is implemented, the checks
above pass, and you have added tests for the new behaviour. Then stop and give
your final answer.

- The request, the specification and the checks above are the only criteria.
  Do not guess at tests you cannot see.
- After your last change, run the checks once. If they pass, finish. Do not
  re-read files or re-check behaviour you have already verified.
- If a check fails, fix that failure and run the checks again. Do not start a
  new round of review.
"""
# What a prompt has right before the section: the end of the rules.
END_OF_RULES = ("what you have, and state clearly in your final answer what was missing.\n",
                WORKSPACE_RULES, SANDBOX_NOTE)


def golden() -> dict[str, str]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))["prompts"]


@pytest.fixture
def cases(toy_repo, toy_index):
    return all_cases(toy_repo.path, toy_index)


def test_the_section_is_the_requested_text():
    assert COMPLETION_RULE == EXPECTED_SECTION


def test_every_case_has_an_expected_prompt(cases):
    assert sorted(cases) == sorted(golden())


def test_off_the_prompts_are_byte_for_byte_the_earlier_ones(cases):
    expected = golden()
    for name, case in cases.items():
        before = expected[name].encode("utf-8")
        assert case().encode("utf-8") == before, name  # the default
        assert case(completion_rule=False).encode("utf-8") == before, name


def test_on_the_prompts_add_only_the_section_after_the_rules(cases):
    expected = golden()
    for name, case in cases.items():
        off, on = expected[name], case(completion_rule=True)
        assert on.count(COMPLETION_RULE) == 1, name
        assert len(on) == len(off) + len(COMPLETION_RULE), name
        at = on.index(COMPLETION_RULE)
        before, after = on[:at], on[at + len(COMPLETION_RULE):]
        assert before + after == off, name  # nothing else differs
        assert before.endswith(END_OF_RULES), name
        assert after == "" or after.startswith("\n# "), name  # the next section follows
        if not name.startswith("team/wrapup"):  # the wrap-up has no "# Rules" heading
            assert "\n# Rules\n" in before, name


def prompts(run_dir: Path) -> dict[str, str]:
    """Every prompt a run wrote, by ``node/prompt_N.md``."""
    return {f"{path.parent.name}/{path.name}": path.read_text(encoding="utf-8")
            for path in sorted((run_dir / "nodes").glob("*/prompt_*.md"))}


def config(run_dir: Path) -> dict:
    return json.loads((run_dir / "config.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("on", [False, True])
def test_a_single_run_adds_it_to_every_attempt_and_records_it(toy_repo, tmp_path, on):
    graph = single_graph("Implement the request.", toy_repo.path)
    # Changing nothing fails both attempts: the second prompt is a retry.
    result = run_graph(graph, toy_repo.path, CommandWorker({"solve": "git status"}),
                       RunOptions(out_dir=tmp_path / "runs", max_attempts=2,
                                  completion_rule=on))
    written = prompts(result.run_dir)
    assert sorted(written) == ["solve/prompt_1.md", "solve/prompt_2.md"]
    assert "# Previous attempt failed" in written["solve/prompt_2.md"]
    for prompt in written.values():
        assert prompt.count(COMPLETION_RULE) == (1 if on else 0)
    assert config(result.run_dir)["completion_rule"] is on
    assert result.summary["config"]["completion_rule"] is on


def test_a_multi_node_run_adds_it_to_merge_repairs(toy_repo, tmp_path):
    from test_merge_repair import graph_for, run

    result = run(toy_repo, tmp_path, graph_for(toy_repo), completion_rule=True)
    written = prompts(result.run_dir)
    assert {"A/prompt_1.md", "B/prompt_1.md", "B/prompt_2.md"} <= set(written)
    assert "# Your work broke after merging" in written["B/prompt_2.md"]
    for name, prompt in written.items():
        assert prompt.count(COMPLETION_RULE) == 1, name
    assert config(result.run_dir)["completion_rule"] is True


def test_a_multi_node_run_adds_it_to_conflict_resolutions(toy_repo, tmp_path):
    from test_coordinator import appender, graph_for, readme_node, run

    graph = graph_for(toy_repo, [readme_node("x"), readme_node("y")])
    commands = {"x": appender(tmp_path, "x"), "y": appender(tmp_path, "y", sleep=0.5)}
    result = run(toy_repo, tmp_path, graph, commands, workers=2, completion_rule=True)
    written = prompts(result.run_dir)
    assert "# Your work conflicts with other nodes' work" in written["y/prompt_2.md"]
    for name, prompt in written.items():
        assert prompt.count(COMPLETION_RULE) == 1, name


@pytest.mark.parametrize("on", [False, True])
def test_a_team_run_adds_it_to_every_worker_but_the_planning_lead(toy_repo, tmp_path, on):
    from test_team import ScriptedWorker, answer, lead, run, task

    # T2 changes nothing the first time: its second prompt is a retry.
    worker = ScriptedWorker({("T2", 1): {"answer": "nothing"}})
    result, _ = run(toy_repo, tmp_path, lead(answer(task("T1"), task("T2"))), worker,
                    completion_rule=on)
    written = prompts(result.run_dir)
    assert {f"{LEAD_PLAN}/prompt_1.md", "T1/prompt_1.md", "T2/prompt_1.md",
            "T2/prompt_2.md", f"{LEAD_WRAPUP}/prompt_1.md"} == set(written)
    assert "# Previous attempt failed" in written["T2/prompt_2.md"]
    for name, prompt in written.items():
        expected = 1 if on and not name.startswith(LEAD_PLAN) else 0
        assert prompt.count(COMPLETION_RULE) == expected, name
    assert config(result.run_dir)["completion_rule"] is on


def test_a_team_conflict_resolution_gets_it(toy_repo, tmp_path):
    from test_team import ScriptedWorker, conflicting_plan, lead, resolve, run, together

    wait = together()
    worker = ScriptedWorker({("T1", 1): wait({"README.md": "one\n"}),
                             ("T2", 1): wait({"README.md": "two\n"}),
                             ("T1", 2): resolve, ("T2", 2): resolve})
    result, _ = run(toy_repo, tmp_path, lead(conflicting_plan()), worker,
                    completion_rule=True)
    written = prompts(result.run_dir)
    conflicted = [name for name, prompt in written.items()
                  if "# Your work conflicts with teammates' work" in prompt]
    assert conflicted
    for name in conflicted:
        assert written[name].count(COMPLETION_RULE) == 1, name


def test_run_command_takes_completion_rule(toy_repo, tmp_path, capsys):
    graph = single_graph("Implement the request.", toy_repo.path)
    graph_path = tmp_path / "graph.json"
    graph_path.write_text(json.dumps(graph.model_dump(mode="json", by_alias=True)),
                          encoding="utf-8")
    command_map = tmp_path / "commands.json"
    command_map.write_text(json.dumps({"solve": "git status"}), encoding="utf-8")
    base = ["run", str(graph_path), "--repo", str(toy_repo.path), "--worker", "command",
            "--command-map", str(command_map), "--max-attempts", "1"]
    for flag, on in (([], False), (["--completion-rule"], True)):
        out = tmp_path / f"runs_{on}"
        main([*base, "--out", str(out), *flag])
        capsys.readouterr()
        (run_dir,) = out.iterdir()
        assert config(run_dir)["completion_rule"] is on
        prompt = (run_dir / "nodes" / "solve" / "prompt_1.md").read_text(encoding="utf-8")
        assert prompt.count(COMPLETION_RULE) == (1 if on else 0)


def test_team_command_takes_completion_rule(toy_repo, tmp_path, monkeypatch):
    request = tmp_path / "request.md"
    request.write_text("Build it.\n", encoding="utf-8")
    seen = []

    def capture(options, _worker, _lead):
        seen.append(options.completion_rule)
        raise RuntimeError("stop here")

    monkeypatch.setattr(team_module, "run_team", capture)
    base = ["team", str(request), "--repo", str(toy_repo.path), "--sandbox", "none"]
    assert main(base) == 2 and main([*base, "--completion-rule"]) == 2
    assert seen == [False, True]
