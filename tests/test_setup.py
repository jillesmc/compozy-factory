"""bin/setup (US-011, US-013 preflight marks): UT-025, UT-027, UT-028, UT-044, UT-046, UT-055 and BR-11.

CompozyOS is faked at the subprocess boundary (tests/conftest.py, with github-app-review's `policy` status,
`secrets set`, restart and `pr_context` answered from the staged version files) and `gh` by a logging fake.
COMPOZY_HOME comes from a real bin/install (`installed`); the policy working copy lives under tmp_path.
Repo A (acme/other-api) is served by the approved version V1; setup onboards B (acme/acme-api).
"""
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import factorylib as fl
import pytest
from conftest import REPO, run, run_tty

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")
state = json.load(open(os.environ["FAKE_GH_STATE"]))
if " ".join(args[:2]) in state.get("fail", []):
    sys.exit("fake gh: injected failure")
if args[:2] == ["label", "list"]:
    print(json.dumps([{"name": n} for n in state["labels"]]))
elif args[:2] == ["label", "create"]:
    state["labels"].append(args[2])
elif args[:2] == ["pr", "list"] and "--head" in args:
    print(json.dumps(state["open"]))
elif args[:2] == ["pr", "list"]:
    print(json.dumps(state["prs"].get(args[args.index("--repo") + 1], [])))
elif args[:2] == ["pr", "create"]:
    state["open"] = [{"number": 241}]
    print("https://github.com/acme/acme-api/pull/241")
else:
    sys.exit(f"fake gh: unhandled {args}")
json.dump(state, open(os.environ["FAKE_GH_STATE"], "w"))
'''
V1_POLICY = ('[repos."acme/other-api"]\ndelivery_base = "develop"\npromotion = { head = "develop", base = "main" }\n'
             'approvers = ["octocat"]\n')
ANSWERS = "acme-api-prod\n1234567\n\noctocat\ny\n"  # New Relic app, account, deploy paths (none), approvers, confirmation
READ_ONLY = (["workspace", "info"], ["extension", "list"],
             ["extension", "exec", "github-app-review", "--cmd", "policy"], ["agent", "info"],
             ["agent", "instance", "list"], ["agent", "heartbeat", "sources"], ["skill", "info"])


def stamped_checkout(dest, home):
    """A copy of the checkout whose conformance records match the installed adapter trees, so these tests do not
    depend on the shipped records being current (they go stale with every adapter change until re-recorded)."""
    for part in ("agents", "tools", "bin", "skills", "contracts", "conformance"):
        shutil.copytree(REPO / part, dest / part, ignore=shutil.ignore_patterns("__pycache__"))
    for record in (dest / "conformance").glob("*.json"):
        data = json.loads(record.read_text())
        data["adapter_digest"] = fl.tree_digest(home / "factory" / "adapters" / f"{data['role']}-{data['provider']}")
        record.write_text(json.dumps(data))
    return dest


@pytest.fixture
def env(fake, installed, tmp_path, home):
    """Fake compozy and gh, extensions active, V1 staged and active for repo A, empty project directory, setup run
    from a stamped checkout."""
    (fake.dir / "gh").write_text(FAKE_GH)
    (fake.dir / "gh").chmod(0o755)
    gh_state, gh_log = tmp_path / "gh.json", tmp_path / "gh.jsonl"
    gh_state.write_text(json.dumps({"labels": [], "open": [], "prs": {"acme/other-api": [{"number": 7}]}}))
    gh_log.write_text("")
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "policy.toml").write_text(V1_POLICY)
    policy_env = {"GITHUB_APP_POLICY_FILE": str(cfg / "policy.toml")}
    _, v1, _ = fl.stage_policy(policy_env)
    fake.load()
    fake.state["extensions"] = [{"name": "newrelic", "version": "0.6.0", "state": "active"},
                                {"name": "github-app-review", "version": "0.3.0", "state": "active"}]
    fake.state["policy"] = {"secret": v1, "running": v1}
    fake.save()
    git_env = {"GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}
    (tmp_path / "gitconfig").write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n"
                                        "[init]\n\tdefaultBranch = develop\n")
    root, origin = tmp_path / "acme-api", tmp_path / "origin.git"
    for args in (["init", "-q", "--bare", str(origin)], ["init", "-q", str(root)]):
        git(git_env, *args)
    (root / "README.md").write_text("# acme-api\n")
    for args in (["add", "."], ["commit", "-q", "-m", "init"], ["remote", "add", "origin", str(origin)],
                 ["push", "-q", "origin", "HEAD:develop"]):
        git(git_env, "-C", str(root), *args)
    fake.log_path.write_text("")  # drop bin/install's read-back calls
    checkout = stamped_checkout(tmp_path / "checkout", home)
    return {**installed, **policy_env, **git_env, "FAKE_GH_STATE": str(gh_state), "FAKE_GH_LOG": str(gh_log),
            "V1": v1, "ORIGIN": str(origin), "CHECKOUT": str(checkout)}


def git(env, *args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True,
                          env={**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, **env}).stdout


@pytest.fixture
def project(tmp_path):
    return tmp_path / "acme-api"


def setup(project, env, answers=ANSWERS, tty=True, repo_root=None, work_key=""):
    """work_key None: no --work-key, so a terminal is asked for it (the next answer line)."""
    repo_root = repo_root or Path(env["CHECKOUT"])
    args = (str(project), "--from", str(REPO / "factory.example.toml"),
            *(() if work_key is None else ("--work-key", work_key)))
    if tty:
        return run_tty("setup", *args, env=env, answer=answers, repo_root=repo_root)
    return run("setup", *args, env=env, stdin=answers, repo_root=repo_root)


def gh_calls(env):
    return [json.loads(c) for c in open(env["FAKE_GH_LOG"]).read().splitlines()]


def mutations(fake):
    return [c for c in fake.calls if not any(c[:len(r)] == r for r in READ_ONLY)]


def snapshot(*dirs):
    return {str(p): p.read_bytes() for d in dirs for p in sorted(d.rglob("*")) if p.is_file()}


def policy_dir(env):
    return fl.policy_paths(env)[0].parent


def test_ut_025_fresh_project_writes_files_creates_labels_and_attaches(fake, env, project):
    proc = setup(project, env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (project / ".compozy/factory/factory.toml").read_bytes() == (REPO / "factory.example.toml").read_bytes()
    assert (project / ".compozy/newrelic.toml").read_text() == 'app = "acme-api-prod"\naccount_id = 1234567\n'
    assert (project / "REVIEW.md").read_text().startswith("# Review conventions")
    assert "preflight  routing factory-auditor claude/sonnet → claude-mm1/sonnet" in proc.stdout.splitlines()  # S8
    fl.load_factory_toml(project)
    assert [c[2] for c in gh_calls(env) if c[:2] == ["label", "create"]] == [
        "factory", "factory:deliver", "factory:in-progress", "factory:blocked"]
    assert [c[3] for c in fake.calls if c[:3] == ["agent", "instance", "create"]] == fl.AGENTS
    assert sum(c[:2] == ["session", "prompt"] for c in fake.calls) == 6  # one boundary turn per new instance
    out = proc.stdout
    for text in ("factory    .compozy/factory/factory.toml written", "newrelic   .compozy/newrelic.toml written",
                 "review     REVIEW.md written from template (edit it)", "labels     created factory, factory:deliver",
                 "attach     boundary factory-auditor ok", "todo       App installation includes acme/acme-api",
                 "todo       the deploy tool reports GitHub Deployments for environment main"):
        assert text in out, out
    # the preflight came first, the confirmation before any mutation
    assert (out.index("preflight  attach 6 agents") < out.index("apply all of the above? [y/N]")
            < out.index("policy     staged"))


def test_s6_2_files_go_out_as_a_reviewed_pr_and_are_staged_in_the_checkout(fake, env, project):
    proc = setup(project, env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = proc.stdout
    assert "preflight  checkout on branch develop" in out
    assert "preflight  open a PR from branch factory/setup into develop with these files" in out
    assert "branch     factory/setup from origin/develop, pushed" in out
    assert "pr         #241 opened into develop (protected paths: review it and merge it outside the factory)" in out
    assert "todo       review PR #241 (protected paths): send `watch: #241 operator` to the factory-pr-watcher" in out
    files = (".compozy/factory/factory.toml", ".compozy/newrelic.toml", "REVIEW.md")
    for rel in files:  # the branch carries exactly the files written to the checkout
        assert git(env, "--git-dir", env["ORIGIN"], "show", f"factory/setup:{rel}") == (project / rel).read_text()
    assert git(env, "-C", str(project), "diff", "--cached", "--name-only").split() == sorted(files)
    create = next(c for c in gh_calls(env) if c[:2] == ["pr", "create"])
    assert create[create.index("--base") + 1] == "develop" and create[create.index("--head") + 1] == "factory/setup"
    # PR before the checkout write, then labels, then attach
    assert out.index("pr         #241") < out.index("factory    .compozy/factory/factory.toml written") \
        < out.index("labels     created") < out.index("attach     attached")


def test_ut_027_policy_switch_keeps_repo_a_served_and_second_run_is_policy_ok(fake, env, project):
    v1 = env["V1"]
    proc = setup(project, env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    working = fl.policy_paths(env)[0]
    v2 = hashlib.sha256(working.read_bytes()).hexdigest()
    assert v2 != v1 and '[repos."acme/acme-api"]\n' in working.read_text()
    assert 'approvers = ["octocat"]' in working.read_text()
    assert (policy_dir(env) / "policies" / f"{v2}.toml").read_bytes() == working.read_bytes()
    assert (policy_dir(env) / "policies" / f"{v1}.toml").is_file()  # V1 stays on disk
    state = fake.load()["policy"]
    assert (state["secret"], state["running"]) == (v2, v2)
    out = proc.stdout
    assert (f"preflight  policy: active digest changes {v1[:12]} -> {v2[:12]} "
            "(repos kept: acme/other-api; added: acme/acme-api)") in out
    assert f"policy     GITHUB_APP_POLICY_DIGEST set; active digest verified {v2[:12]} (old version kept)" in out
    assert "policy     acme/other-api still served (pr_context smoke ok)" in out
    # order: stage → set → (stale) → restart → verified → smoke → project files
    names = [" ".join(c[:3]) for c in fake.calls]
    order = ["extension secrets set", "extension disable github-app-review", "extension enable github-app-review",
             "tool invoke ext__github_app_review__pr_context"]
    assert [names.index(n) for n in order] == sorted(names.index(n) for n in order)
    assert out.index("still served") < out.index(".compozy/factory/factory.toml written")
    smoke = run_cz(env, "tool", "invoke", "ext__github_app_review__pr_context", "--input",
                   json.dumps({"repo": "acme/other-api", "number": 7}))
    assert smoke.returncode == 0  # repo A right after the switch

    versions = sorted((policy_dir(env) / "policies").iterdir())
    again = setup(project, env, answers="")
    assert again.returncode == 0, again.stdout
    assert f"preflight  policy ok (acme/acme-api served by the active version {v2[:12]})" in again.stdout
    assert sorted((policy_dir(env) / "policies").iterdir()) == versions


def run_cz(env, *args):
    return subprocess.run(["compozy", *args], capture_output=True, text=True, env={**os.environ, **env})


def test_ut_028_rerun_on_a_configured_project_changes_nothing(fake, env, project):
    assert setup(project, env).returncode == 0
    before = snapshot(project, policy_dir(env))
    fake.log_path.write_text("")
    open(env["FAKE_GH_LOG"], "w").close()
    proc = setup(project, env, answers="", tty=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.splitlines()[-1] == "setup      nothing to apply: every step ok/exists"
    for text in ("preflight  exists .compozy/factory/factory.toml", "preflight  exists .compozy/newrelic.toml",
                 "preflight  exists REVIEW.md", "preflight  labels exist", "preflight  policy ok",
                 "preflight  attach ok (instances exist)"):
        assert text in proc.stdout, proc.stdout
    assert "write " not in proc.stdout and "apply all" not in proc.stdout
    assert snapshot(project, policy_dir(env)) == before
    assert mutations(fake) == []
    assert [c[:2] for c in gh_calls(env)] == [["label", "list"]]


def test_ut_044_policy_needed_without_tty_refuses_with_zero_mutations(fake, env, project):
    before = snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"]))
    proc = setup(project, env, answers="acme-api-prod\n1234567\n", tty=False)
    assert proc.returncode == 1
    assert proc.stdout.splitlines()[-1] == "refused: policy confirmation needs an interactive terminal"
    assert "preflight  policy: setup adds this block to the working copy" in proc.stdout
    assert 'approvers = <asked at the terminal>' in proc.stdout
    assert mutations(fake) == []
    assert gh_calls(env) == []
    assert snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"])) == before


def test_ut_046_preflight_marks_each_protected_write(fake, env, project):
    proc = setup(project, env, answers="acme-api-prod\n1234567\n", tty=False)
    marked = [line for line in proc.stdout.splitlines() if line.endswith("(protected path)")]
    assert [line.split()[2] for line in marked] == [".compozy/factory/factory.toml", ".compozy/newrelic.toml",
                                                    "REVIEW.md"]
    assert all(line.startswith("preflight  write ") for line in marked)
    assert fl.is_protected(".compozy/profiles/default/agents/factory-reviewer/AGENT.md")  # same list, UT-071


def test_ut_055_unverified_switch_sets_the_digest_back_and_writes_no_project_file(fake, env, project):
    fake.load()
    fake.state["policy"]["stuck"] = True
    fake.save()
    proc = setup(project, env)
    assert proc.returncode == 1, proc.stdout
    assert proc.stdout.splitlines()[-1] == ("refused: policy switch not verified (active digest not verified after a "
                                            "restart); no project file written")
    sets = [c for c in fake.calls if c[:3] == ["extension", "secrets", "set"]]
    assert len(sets) == 2
    assert_rolled_back(fake, env, project, proc)


def assert_rolled_back(fake, env, project, proc):
    """Digest back on V1 and verified, extension enabled, no project file, no PR, label or instance; exit 1."""
    assert proc.returncode == 1, proc.stdout
    assert f"policy     GITHUB_APP_POLICY_DIGEST set back to {env['V1'][:12]}; verified active, extension enabled" \
        in proc.stdout, proc.stdout
    state = fake.load()["policy"]
    assert (state["secret"], state["running"], state.get("enabled", True)) == (env["V1"], env["V1"], True)
    assert not (project / ".compozy").exists() and not (project / "REVIEW.md").exists()
    assert not [c for c in gh_calls(env) if c[:2] in (["label", "create"], ["pr", "create"])]
    assert not [c for c in fake.calls if c[:3] == ["agent", "instance", "create"]]
    smoke = run_cz(env, "tool", "invoke", "ext__github_app_review__pr_context", "--input",
                   json.dumps({"repo": "acme/other-api", "number": 7}))
    assert smoke.returncode == 0  # repo A still served


def inject(fake, **state):
    fake.load()
    fake.state.update(state)
    fake.save()


def test_s6_1_gh_pr_list_failure_during_the_smoke_rolls_back(fake, env, project):
    gh_state = json.loads(open(env["FAKE_GH_STATE"]).read())
    gh_state["fail"] = ["pr list"]
    open(env["FAKE_GH_STATE"], "w").write(json.dumps(gh_state))
    proc = setup(project, env)
    assert proc.stdout.splitlines()[-1].startswith("refused: policy switch not verified (gh pr list")
    assert_rolled_back(fake, env, project, proc)


def test_s6_1_extension_enable_failure_after_the_restart_rolls_back_and_reenables(fake, env, project):
    inject(fake, fail={"extension enable": 1})  # the restart's enable fails once, leaving the extension disabled
    proc = setup(project, env)
    assert "injected failure extension enable" in proc.stdout.splitlines()[-1]
    enables = [c for c in fake.calls if c[:2] == ["extension", "enable"]]
    assert len(enables) == 2  # the failed one and the rollback's
    assert_rolled_back(fake, env, project, proc)


def test_s6_1_policy_status_failure_after_secrets_set_rolls_back(fake, env, project):
    inject(fake, fail_after_set={"extension exec": 1})
    proc = setup(project, env)
    assert "injected failure extension exec" in proc.stdout.splitlines()[-1]
    assert_rolled_back(fake, env, project, proc)


def test_s6_1_failed_rollback_prints_the_manual_commands(fake, env, project):
    inject(fake, fail={"extension enable": 5})
    proc = setup(project, env)
    assert proc.returncode == 1
    assert "policy     GITHUB_APP_POLICY_DIGEST set back NOT verified" in proc.stdout
    assert f"             printf {env['V1']} | compozy extension secrets set github-app-review" in proc.stdout
    assert "             compozy extension enable github-app-review" in proc.stdout
    assert not (project / ".compozy").exists()


def test_s6_3_preflight_shows_the_exact_block_of_every_added_repository(fake, env, project):
    working = fl.policy_paths(env)[0]
    extra = '[repos."acme/c"]\ndelivery_base = "main"\napprovers = ["mallory"]\n'
    working.write_text(V1_POLICY + "\n" + extra)
    proc = setup(project, env, answers="acme-api-prod\n1234567\n\noctocat\nn\n")
    out = proc.stdout
    assert "preflight  policy: this block, already in the working copy" in out
    assert "\n".join("             " + t for t in extra.splitlines()) in out
    assert "preflight  policy: setup adds this block to the working copy" in out
    assert "added: acme/acme-api, acme/c)" in out
    # the onboarded repo already in the working copy: its exact block is shown too
    working.write_text(V1_POLICY + "\n" + fl.policy_block("acme/acme-api", "develop", "main", ["hubot"]))
    out = setup(project, env, answers="acme-api-prod\n1234567\n\nn\n").stdout
    assert ("preflight  policy: this block, already in the working copy" in out
            and '             approvers = ["hubot"]' in out)


def test_s6_4_a_working_copy_edited_during_the_prompt_is_refused(fake, env, project):
    working = fl.policy_paths(env)[0]
    import pty
    full = {**{k: v for k, v in os.environ.items() if not k.startswith("COMPOZY_")}, **env}
    master, slave = pty.openpty()
    argv = [str(Path(env["CHECKOUT"]) / "bin" / "setup"), str(project), "--from", str(REPO / "factory.example.toml"),
            "--work-key", ""]
    proc = subprocess.Popen(argv, stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=full)
    os.close(slave)
    os.write(master, b"acme-api-prod\n1234567\n\noctocat\n")
    seen = ""
    while not seen.endswith("[y/N] "):  # the preflight is done and waits at the confirmation
        seen += proc.stdout.read(1) or pytest.fail(seen)
    working.write_text(working.read_text() + "# edited meanwhile\n")
    os.write(master, b"y\n")
    out, _ = proc.communicate(timeout=60)
    os.close(master)
    assert proc.returncode == 1
    assert out.splitlines()[-1] == (f"refused: the policy working copy {working} changed during setup; "
                                    "nothing staged or switched")
    assert working.read_text().endswith("# edited meanwhile\n")
    assert fake.load()["policy"]["secret"] == env["V1"] and not (project / ".compozy").exists()


def test_s6_5_served_repo_with_another_promotion_is_refused(fake, env, project):
    working = fl.policy_paths(env)[0]
    working.write_text(V1_POLICY + "\n" + fl.policy_block("acme/acme-api", "develop", "release", ["octocat"]))
    _, v, _ = fl.stage_policy(env)
    inject(fake, policy={"secret": v, "running": v})
    proc = setup(project, env, answers="acme-api-prod\n1234567\n", tty=False)
    assert proc.returncode == 1
    assert proc.stdout.splitlines()[-1] == (
        "refused: the active policy has delivery_base develop, promotion develop -> release for acme/acme-api; "
        "factory.toml gives base develop, promotion develop -> main; edit the working copy by hand, then run "
        "bin/stage-policy")


def test_s6_6_eof_at_the_approvers_prompt_refuses_without_traceback(fake, env, project):
    proc = setup(project, env, answers="acme-api-prod\n1234567\n\n\x04")
    assert proc.returncode == 1
    assert proc.stdout.splitlines()[-1].endswith(": refused: approvers: no answer (end of input)")
    assert "Traceback" not in proc.stderr


def test_br_11_unsupported_adapter_refused_in_preflight_with_zero_mutations(fake, env, project, repo):
    shutil.rmtree(repo / "conformance", ignore_errors=True)  # this checkout ships no conformance records
    before = snapshot(project, policy_dir(env))
    proc = setup(project, env, repo_root=repo)
    assert proc.returncode == 1
    assert proc.stdout.splitlines()[-1].startswith("refused: adapter signals/newrelic is not supported "
                                                   "(conformance record missing); pass --allow-unsupported-adapter")
    assert mutations(fake) == [] and gh_calls(env) == [] and snapshot(project, policy_dir(env)) == before


def test_from_never_overwrites_an_existing_factory_toml(fake, env, project):
    toml = project / ".compozy/factory/factory.toml"
    toml.parent.mkdir(parents=True)
    toml.write_text("[language]\nposts = \"en\"\n")
    proc = setup(project, env, tty=False)
    assert proc.returncode == 1
    assert proc.stdout.strip().splitlines()[-1] == (
        f"refused: .compozy/factory/factory.toml exists and differs from --from {REPO / 'factory.example.toml'}; "
        "re-run without --from to keep it")
    assert toml.read_text() == "[language]\nposts = \"en\"\n" and fake.calls == []


def test_s7_from_refuses_a_factory_toml_an_earlier_run_extended(fake, env, project):
    """S7: an earlier run appended the deploy trigger set; re-running with the same --from names the fix."""
    toml = project / ".compozy/factory/factory.toml"
    toml.parent.mkdir(parents=True)
    text = (REPO / "factory.example.toml").read_text() + '\n[[roles.deploy.paths]]\nincludes = ["src/**"]\n'
    toml.write_text(text)
    proc = setup(project, env, tty=False)
    assert proc.stdout.splitlines()[-1] == (
        f"refused: .compozy/factory/factory.toml exists and differs from --from {REPO / 'factory.example.toml'}; "
        "re-run without --from to keep it")
    assert proc.returncode == 1 and toml.read_text() == text and fake.calls == []


def assert_refused_in_preflight(fake, env, project, proc, before, last):
    """Refused before the confirmation: policy still V1, no mutation, no gh call, nothing written."""
    assert proc.returncode == 1, proc.stdout
    assert proc.stdout.splitlines()[-1] == last
    assert "apply all of the above" not in proc.stdout
    assert fake.load()["policy"]["secret"] == env["V1"] and mutations(fake) == []
    assert not [c for c in gh_calls(env) if c[:2] != ["label", "list"]]
    assert snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"])) == before


def test_s6_8_review_md_differing_on_origin_base_refuses_in_preflight(fake, env, project, tmp_path):
    other = tmp_path / "other"
    git(env, "clone", "-q", env["ORIGIN"], str(other))
    (other / "REVIEW.md").write_text("# Someone else's review rules\n")
    git(env, "-C", str(other), "add", "REVIEW.md")
    git(env, "-C", str(other), "commit", "-q", "-m", "review rules")
    git(env, "-C", str(other), "push", "-q", "origin", "HEAD:develop")
    git(env, "-C", str(project), "fetch", "-q", "origin")  # origin/develop has it; the checkout is behind
    before = snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"]))
    proc = setup(project, env)
    assert_refused_in_preflight(fake, env, project, proc, before, (
        "refused: REVIEW.md exists on origin/develop but not in the checkout; update the checkout (git pull), "
        "then re-run"))


def test_s6_8_setup_branch_with_other_files_on_origin_refuses_in_preflight(fake, env, project):
    git(env, "-C", str(project), "push", "-q", "origin", "HEAD:refs/heads/factory/setup")
    before = snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"]))
    proc = setup(project, env)
    assert_refused_in_preflight(fake, env, project, proc, before, (
        "refused: branch factory/setup already exists on origin with other files (its PR is pending: merge it, "
        "or delete the branch to start over)"))


def test_s6_9_checkout_off_base_or_with_staged_changes_refuses_in_preflight(fake, env, project):
    git(env, "-C", str(project), "checkout", "-q", "-b", "feature")
    before = snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"]))
    proc = setup(project, env)
    assert "preflight  checkout on branch feature" in proc.stdout
    assert_refused_in_preflight(fake, env, project, proc, before, (
        "refused: the checkout is on feature, not the delivery base develop; check out develop (setup stages the "
        "files there), then re-run"))
    git(env, "-C", str(project), "checkout", "-q", "develop")
    (project / "notes.txt").write_text("work in progress\n")
    git(env, "-C", str(project), "add", "notes.txt")
    before = snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"]))
    proc = setup(project, env)
    assert_refused_in_preflight(fake, env, project, proc, before,
                                "refused: the checkout's index has staged changes; commit or unstage them, then re-run")


def test_s6_8_rerun_after_a_failed_pr_create_reuses_the_identical_branch(fake, env, project):
    gh_state = json.loads(open(env["FAKE_GH_STATE"]).read())
    gh_state["fail"] = ["pr create"]
    open(env["FAKE_GH_STATE"], "w").write(json.dumps(gh_state))
    first = setup(project, env)
    assert first.returncode == 1 and "branch     factory/setup from origin/develop, pushed" in first.stdout
    assert not (project / ".compozy").exists()  # the checkout is written only after the PR
    gh_state = json.loads(open(env["FAKE_GH_STATE"]).read())
    gh_state["fail"] = []
    open(env["FAKE_GH_STATE"], "w").write(json.dumps(gh_state))
    again = setup(project, env, answers="acme-api-prod\n1234567\n\ny\n")
    assert again.returncode == 0, again.stdout + again.stderr
    assert "preflight  branch factory/setup already on origin with these files; open or reuse its PR" in again.stdout
    assert "pr         #241 opened into develop" in again.stdout and (project / "REVIEW.md").is_file()


def test_fix6_setup_asks_for_deploy_trigger_sets_on_a_terminal(fake, env, project):
    answers = "acme-api-prod\n1234567\nsrc/**/*.{py,js}, Dockerfile\n**/*.md\nweb/**\n\n\noctocat\ny\n"
    proc = setup(project, env, answers=answers)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = proc.stdout
    for prompt in ("deploy     trigger set 1 includes (comma-separated globs; a comma inside {} or [] stays in its glob; empty: done):",
                   "deploy     trigger set 1 excludes (comma-separated globs; a comma inside {} or [] stays in its glob; empty: none):",
                   "deploy     trigger set 3 includes"):
        assert prompt in out, prompt
    assert "preflight  deploy trigger set 1: includes src/**/*.{py,js}, Dockerfile; excludes **/*.md" in out
    assert "preflight  deploy trigger set 2: includes web/**\n" in out
    assert out.index("preflight  deploy trigger set 1") < out.index("apply all of the above? [y/N]")
    _, conf = fl.load_factory_toml(project)
    assert conf["roles"]["deploy"]["paths"] == [{"includes": ["src/**/*.{py,js}", "Dockerfile"], "excludes": ["**/*.md"]},
                                                {"includes": ["web/**"]}]


def test_fix6_setup_notes_absent_deploy_paths(fake, env, project):
    proc = setup(project, env, answers="acme-api-prod\n1234567\n", tty=False)  # no terminal: never asked
    assert "deploy     paths that trigger" not in proc.stdout and f"preflight  {fl.NO_DEPLOY_PATHS}" in proc.stdout
    proc = setup(project, env)  # empty answer: absent
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"preflight  {fl.NO_DEPLOY_PATHS}" in proc.stdout and "every train waits for a Deployment" in proc.stdout
    assert "paths" not in fl.load_factory_toml(project)[1]["roles"]["deploy"]


def test_s7_an_info_exclude_rule_refuses_in_preflight_and_names_it(fake, env, project):
    """S7: an ignore rule `git add` would hit (the checkout's or the PR worktree's) refuses before the switch."""
    exclude = project / ".git/info/exclude"
    lineno = len(exclude.read_text().splitlines()) + 1
    exclude.write_text(exclude.read_text() + ".compozy/\n")
    before = snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"]))
    proc = setup(project, env)
    assert_refused_in_preflight(fake, env, project, proc, before, (
        f"refused: .compozy/factory/factory.toml is ignored by .git/info/exclude:{lineno} (.compozy/) — narrow "
        "that rule, then re-run"))


def test_s7_a_gitignore_rule_refuses_in_preflight_and_names_it(fake, env, project):
    (project / ".gitignore").write_text("*.log\nREVIEW.md\n")
    git(env, "-C", str(project), "add", ".gitignore")
    git(env, "-C", str(project), "commit", "-q", "-m", "ignore")
    git(env, "-C", str(project), "push", "-q", "origin", "HEAD:develop")
    before = snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"]))
    proc = setup(project, env)
    assert_refused_in_preflight(fake, env, project, proc, before, (
        "refused: REVIEW.md is ignored by .gitignore:2 (REVIEW.md) — narrow that rule, then re-run"))


def test_s7_setup_refuses_over_always_on_capacity_in_preflight(fake, env, project):
    fake.load()
    fake.state["active_elsewhere"], fake.state["max_active_instances"] = 10, 10  # run 3: 6 monorepo + 4 worker
    fake.save()
    before = snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"]))
    proc = setup(project, env)
    assert_refused_in_preflight(fake, env, project, proc, before, (
        "refused: always-on capacity: 10 active + 6 new > 10 (agents.always_on.max_active_instances); raise it, "
        "then re-run"))


def test_s7_setup_rerun_counts_only_the_missing_agents(fake, env, project):
    fake.load()
    fake.state["instances"] = [{"id": f"ainst-{a}", "agent_name": a, "state": "active"} for a in fl.AGENTS[:4]]
    fake.state["active_elsewhere"], fake.state["max_active_instances"] = 6, 11
    fake.save()
    before = snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"]))
    proc = setup(project, env)
    assert_refused_in_preflight(fake, env, project, proc, before, (
        "refused: always-on capacity: 10 active + 2 new > 11 (agents.always_on.max_active_instances); raise it, "
        "then re-run"))
    fake.load()
    fake.state["max_active_instances"] = 12
    fake.save()
    proc = setup(project, env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [c[3] for c in fake.calls if c[:3] == ["agent", "instance", "create"]] == fl.AGENTS[4:]


TITLE = "onboard the factory (factory.toml, newrelic.toml, REVIEW.md)"


def test_s7_work_key_asked_on_the_terminal_goes_into_the_pr_title(fake, env, project):
    proc = setup(project, env, answers="acme-api-prod\n1234567\n\noctocat\nOTHER-18085\ny\n", work_key=None)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    title = f"chore: OTHER-18085 {TITLE}"
    assert f"preflight  PR title: {title} (an already open PR keeps its title)" in proc.stdout
    assert fl.NO_WORK_KEY not in proc.stdout
    create = next(c for c in gh_calls(env) if c[:2] == ["pr", "create"])
    assert create[create.index("--title") + 1] == title


def test_s7_without_a_work_key_the_title_stays_and_a_note_says_so(fake, env, project):
    proc = setup(project, env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"preflight  PR title: chore: {TITLE} (an already open PR keeps its title)" in proc.stdout
    assert f"note       {fl.NO_WORK_KEY}" in proc.stdout
    create = next(c for c in gh_calls(env) if c[:2] == ["pr", "create"])
    assert create[create.index("--title") + 1] == f"chore: {TITLE}"


def test_s7_a_malformed_work_key_refuses_in_preflight(fake, env, project):
    before = snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"]))
    proc = setup(project, env, work_key="acme-18085")
    assert_refused_in_preflight(fake, env, project, proc, before, (
        "refused: work key 'acme-18085' does not match the work/jira adapter's key_format "
        "^[A-Z][A-Z0-9]+-\\d+$; fix --work-key, then re-run"))


def commit_gitignore(env, project, text):
    (project / ".gitignore").write_text(text)
    for args in (["add", ".gitignore"], ["commit", "-q", "-m", "ignore"], ["push", "-q", "origin", "HEAD:develop"]):
        git(env, "-C", str(project), *args)


def test_f7_1_a_negated_rule_allows_the_file(fake, env, project):
    commit_gitignore(env, project, "*.md\n!REVIEW.md\n")
    proc = setup(project, env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ignored" not in proc.stdout


def test_f7_4_the_base_trees_ignore_rule_refuses_though_the_checkout_dropped_it(fake, env, project):
    """The PR worktree is built from origin/develop, whose committed .gitignore still lists REVIEW.md."""
    commit_gitignore(env, project, "*.log\nREVIEW.md\n")
    (project / ".gitignore").write_text("*.log\n")  # unstaged edit in the checkout only
    before = snapshot(project, policy_dir(env), fl.Path(env["COMPOZY_HOME"]))
    proc = setup(project, env)
    assert_refused_in_preflight(fake, env, project, proc, before, (
        "refused: REVIEW.md is ignored by origin/develop:.gitignore:2 (REVIEW.md) — narrow that rule, then re-run"))


def key_conf(provider):
    conf = fl.tomllib.loads((REPO / "factory.example.toml").read_text())
    conf["roles"]["work"]["provider"] = provider
    return conf


def refused_key(capsys, conf, key, root):
    with pytest.raises(SystemExit):
        fl.work_key(conf, key, False, root)
    return capsys.readouterr().out.strip()


def test_f7_2_the_installed_adapters_key_format_decides(installed, project, monkeypatch, capsys):
    """An overridden work adapter's key_format regex is enforced, not the bundled Jira shape."""
    monkeypatch.setenv("COMPOZY_HOME", installed["COMPOZY_HOME"])
    home = fl.Path(installed["COMPOZY_HOME"])
    adapter = home / "factory/adapters/work-jira"
    skill = adapter / "SKILL.md"
    skill.write_text(skill.read_text().replace('"^[A-Z][A-Z0-9]+-\\\\d+$"', '"^ACME-\\\\d+$"'))
    record = fl.installed_record(home)
    record["adapters"]["work-jira"]["tree"] = fl.tree_digest(adapter)
    fl.write_json(home / "factory/installed.json", record)
    conf = key_conf("jira")
    assert fl.work_key(conf, "ACME-7", False, project) == "ACME-7"
    assert refused_key(capsys, conf, "OTHER-18085", project) == (
        "refused: work key 'OTHER-18085' does not match the work/jira adapter's key_format ^ACME-\\d+$; "
        "fix --work-key, then re-run")


def test_f7_2_a_key_with_whitespace_is_refused_for_any_provider(installed, project, monkeypatch, capsys):
    monkeypatch.setenv("COMPOZY_HOME", installed["COMPOZY_HOME"])
    for provider in ("jira", "custom"):
        assert refused_key(capsys, key_conf(provider), "ACME-1\nsecond line", project) == (
            "refused: work key 'ACME-1\\nsecond line' contains whitespace; fix --work-key, then re-run")


def test_f7_5_github_work_keys_are_hash_numbers(installed, project, monkeypatch, capsys):
    monkeypatch.setenv("COMPOZY_HOME", installed["COMPOZY_HOME"])
    conf = key_conf("github")
    assert fl.work_key(conf, "#123", False, project) == "#123"
    for bad in ("GH-1", "123"):
        assert refused_key(capsys, conf, bad, project).startswith(f"refused: work key '{bad}' does not match the "
                                                                  "work/github adapter's key_format ^#\\d+$")


def test_setup_refuses_newrelic_before_0_6_0(fake, env, project):
    """The signals adapter reads `accounts` and the `logs_*` placeholders, which newrelic 0.6.0 introduced."""
    fake.load()
    fake.state["extensions"][0]["version"] = "0.5.0"
    fake.save()
    proc = setup(project, env)
    assert "refused: extension newrelic 0.5.0 is active; needs an active 0.6.0 or later" in proc.stdout, proc.stdout
    assert mutations(fake) == []
