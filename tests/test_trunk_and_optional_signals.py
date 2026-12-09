"""Trunk-based delivery (`base` equals `release`: no promotion PR, the operator merges every delivery PR on
GitHub) and an optional `[roles.signals]` (a project with nothing to observe has no sentinel and no auditor)."""
import re
from pathlib import Path
import subprocess
import sys

import factorylib as fl
from conftest import REPO, run_tty
from test_setup import env, project  # noqa: F401  (fixtures)

SIGNALS = '[roles.signals]\nprovider = ["newrelic"]'


def without_signals(text):
    """factory.example.toml without the [roles.signals] tables and without the [team] agents list (default)."""
    start, end = text.index("[roles.signals]"), text.index("[roles.code]")
    return re.sub(r"(?ms)^agents = \[.*?\]\n", "", text[:start] + text[end:])


def trunk_toml(text, branch="develop"):
    text = re.sub(r'(?m)^base = "develop".*$', f'base = "{branch}"', text)
    return re.sub(r'(?m)^release = "main".*$', f'release = "{branch}"', text)


def load(ws):
    proc = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(REPO / 'bin')!r}); "
                           f"import factorylib as fl; from pathlib import Path; fl.load_factory_toml(Path({str(ws)!r}))"],
                          capture_output=True, text=True)
    return proc.returncode, proc.stdout.strip()


def test_signals_is_optional_and_drops_the_sentinel_and_the_auditor(workspace):
    toml = workspace / ".compozy" / "factory" / "factory.toml"
    toml.write_text(without_signals(toml.read_text()))
    _, conf = fl.load_factory_toml(workspace)
    assert not fl.has_signals(conf) and "signals" not in fl.configured_roles(conf)
    assert all(role != "signals" for role, _ in fl.adapters(workspace, conf))
    assert fl.team(conf) == ["factory-scribe", "factory-dispatcher", "factory-pr-watcher", "factory-gatekeeper"]


def test_a_signal_agent_without_signals_is_refused(workspace):
    toml = workspace / ".compozy" / "factory" / "factory.toml"
    text = toml.read_text()
    toml.write_text(text[:text.index("[roles.signals]")] + text[text.index("[roles.code]"):])
    assert load(workspace) == (1, f"refused: {toml} [team] agents lists factory-sentinel, which needs [roles.signals]")


def test_with_signals_the_default_team_is_unchanged(workspace):
    _, conf = fl.load_factory_toml(workspace)
    assert fl.has_signals(conf) and fl.team(conf) == fl.AGENTS and not fl.trunk(conf)


def test_trunk_is_base_equal_to_release(workspace):
    toml = workspace / ".compozy" / "factory" / "factory.toml"
    toml.write_text(trunk_toml(toml.read_text(), "main"))
    _, conf = fl.load_factory_toml(workspace)
    assert fl.trunk(conf)


def test_trunk_policy_block_has_no_promotion_and_no_approvers():
    block = fl.policy_block("acme/docs", "main", "main", None)
    assert block == '[repos."acme/docs"]\ndelivery_base = "main"\n'
    assert fl.parse_policy(block.encode(), "block")["acme/docs"] == {
        "repo": "acme/docs", "delivery_base": "main", "promotion": None, "approvers": []}
    promoted = fl.parse_policy(fl.policy_block("acme/api", "develop", "main", ["octocat"]).encode(), "b")["acme/api"]
    assert promoted["promotion"] == {"head": "develop", "base": "main"} and promoted["approvers"] == ["octocat"]


def test_setup_preflight_of_a_trunk_project_without_signals(fake, env, project, tmp_path):  # noqa: F811
    source = tmp_path / "trunk.toml"
    source.write_text(trunk_toml(without_signals((REPO / "factory.example.toml").read_text())))
    # no New Relic questions, deploy paths (none), no approvers question, confirmation refused
    proc = run_tty("setup", str(project), "--from", str(source), "--work-key", "", env=env, answer="\nn\n",
                   repo_root=Path(env["CHECKOUT"]))
    out = proc.stdout
    assert "write .compozy/newrelic.toml" not in out and "New Relic app name" not in out, out
    assert "promotion approvers" not in out, out
    block = ('             [repos."acme/acme-api"]\n             delivery_base = "develop"\n'
             "preflight  policy: active digest changes")
    assert block in out, out
    assert "preflight  attach 4 agents" in out, out
    assert "factory-sentinel" not in out and "factory-auditor" not in out, out
    assert out.rstrip().endswith("refused: not confirmed; nothing applied"), out


def test_gatekeeper_trunk_mode_hands_over_and_never_merges():
    text = (REPO / "agents" / "factory-gatekeeper" / "AGENT.md").read_text()
    trunk = text[text.index("## Trunk-based"):text.index("## Promotion PR base → release")]
    assert "You never call `code.pr_merge` or `code.promotion_upsert` here." in trunk
    assert '`kind: "pull_request"` on the PR\'s head branch' in trunk
    assert "Run **Deploy** from step 3 with this PR in place of the promotion PR" in trunk
    assert "Not in trunk-based mode: go to **Trunk-based**." in text
    assert "`refused: in trunk-based mode the operator merges on GitHub`" in text
    assert "handed #<pr> at <sha>" in text.split("## Grammar")[1]


def without_deploy(text):
    """factory.example.toml without the [roles.deploy] tables (the last role of the example)."""
    return text[:text.index("[roles.deploy]")]


def test_deploy_is_optional_and_resolves_no_deploy_adapter(workspace):
    toml = workspace / ".compozy" / "factory" / "factory.toml"
    toml.write_text(without_deploy(toml.read_text()))
    _, conf = fl.load_factory_toml(workspace)
    assert not fl.has_deploy(conf) and "deploy" not in fl.configured_roles(conf)
    assert all(role != "deploy" for role, _ in fl.adapters(workspace, conf))
    assert fl.team(conf) == fl.AGENTS  # the deploy role starts and stops no agent


def test_gatekeeper_without_deploy_role_records_the_merge_as_the_delivery():
    text = (REPO / "agents" / "factory-gatekeeper" / "AGENT.md").read_text()
    assert "`[roles.deploy] provider`" not in text.split("## Adapters")[0]  # not a required key
    assert "no deploy: no deploy role" in text
