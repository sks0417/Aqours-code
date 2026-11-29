"""The worker prompts compared byte for byte by ``test_completion_rule.py``.

Every case is a function that takes the prompt builder's keyword arguments
(``completion_rule=...``, or none) and returns one prompt. The expected
prompts in ``completion_rule_golden.json`` were produced by these cases with
the prompting code as it was before ``completion_rule`` existed; they must
never be regenerated from the current code.
"""
from __future__ import annotations

from collections.abc import Callable

from aqours_code.taskgraph.context_pack import build_context_pack
from aqours_code.taskgraph.prompting import CONFLICT_SECTION, AttemptFailure, build_node_prompt
from aqours_code.taskgraph.single import single_graph
from aqours_code.taskgraph.team import (
    TaskState,
    TeamTask,
    build_teammate_prompt,
    build_wrapup_prompt,
    retry_section,
)
from taskgraph_support import make_graph, make_node

REQUEST = "# The request\n\nAdd a retry limit to the job runner.\n"
CHECK_OUTPUT = "$ python -m pytest -q\nF\nE   AssertionError: 2 != 3\n[exit 1, 0.4s]\n"


def node_cases(repo, index) -> dict[str, Callable[..., str]]:
    """Graph worker prompts: single and multi-node, first attempts, retries, repairs."""
    single = single_graph(REQUEST, repo, ["python -m pytest -q"])
    solve = single.nodes[0]
    one = make_graph([make_node("P", modify=("runner.py",))])
    many = make_graph([
        make_node("C", kind="contract", modify=("store.py",), provides=("store.py::JobStore",)),
        make_node("P", modify=("runner.py",), requires=("store.py::JobStore",)),
    ])
    contract, worker = many.nodes
    packs = {node.id + str(len(graph.nodes)): build_context_pack(node, repo)
             for graph in (one, many) for node in graph.nodes}

    def node_prompt(graph, node, attempt=1, failure=None, sandbox="none"):
        pack = packs.get(node.id + str(len(graph.nodes)))
        return lambda **kwargs: build_node_prompt(graph, node, index, attempt, failure,
                                                  sandbox=sandbox, context_pack=pack,
                                                  **kwargs)

    retry = AttemptFailure("check_failed", CHECK_OUTPUT)
    return {
        "single": node_prompt(single, solve),
        "single_docker": node_prompt(single, solve, sandbox="docker"),
        "single_retry": node_prompt(single, solve, 2, retry),
        "single_retry_timeout": node_prompt(
            single, solve, 2, AttemptFailure("check_failed", CHECK_OUTPUT, timed_out=True)),
        "single_no_changes": node_prompt(
            single, solve, 2,
            AttemptFailure("no_changes", "The attempt finished without changing any file.")),
        "one_node_pack": node_prompt(one, one.nodes[0]),
        "multi_contract": node_prompt(many, contract),
        "multi_worker": node_prompt(many, worker),
        "multi_worker_docker_retry": node_prompt(many, worker, 2, retry, "docker"),
        "multi_conflict": node_prompt(
            many, worker, 3, AttemptFailure("merge_conflict", conflict_files=["runner.py"])),
        "multi_merge_repair": node_prompt(
            many, worker, 3, AttemptFailure("post_merge_check_failed", CHECK_OUTPUT,
                                            after_merge=True)),
        "multi_merge_repair_conflict": node_prompt(
            many, worker, 3, AttemptFailure("post_merge_check_failed", CHECK_OUTPUT,
                                            after_merge=True, timed_out=True,
                                            conflict_files=["runner.py", "store.py"])),
    }


def team_cases() -> dict[str, Callable[..., str]]:
    """Team prompts written by the teammates' and wrap-up worker."""
    state = TaskState(TeamTask(id="T1", title="retry limit",
                               description="Add MAX_ATTEMPTS handling to runner.py.",
                               files=["runner.py", "tests/test_runner.py"]))
    task_list = "- T1 [in_progress] retry limit — files: runner.py — blocked by: (none)"
    reports = "## T0 setup\n\nDone."
    team = task_list.replace("in_progress", "completed") + "\n\n## T1 [completed] retry limit"

    def teammate(sandbox="none", extra=""):
        return lambda **kwargs: build_teammate_prompt(REQUEST, state, task_list, reports,
                                                      sandbox=sandbox, extra=extra, **kwargs)

    def wrapup(sandbox="none"):
        return lambda **kwargs: build_wrapup_prompt(REQUEST, team, CHECK_OUTPUT,
                                                    sandbox=sandbox, **kwargs)

    return {
        "teammate": teammate(),
        "teammate_docker": teammate("docker"),
        "teammate_retry": teammate(
            extra=retry_section(2, AttemptFailure("no_changes", "nothing changed"))),
        "teammate_conflict": teammate(
            "docker", CONFLICT_SECTION.substitute(who="teammates", files="runner.py")),
        "wrapup": wrapup(),
        "wrapup_docker": wrapup("docker"),
    }


def all_cases(repo, index) -> dict[str, Callable[..., str]]:
    """Every case, by name."""
    return {**{f"node/{name}": case for name, case in node_cases(repo, index).items()},
            **{f"team/{name}": case for name, case in team_cases().items()}}
