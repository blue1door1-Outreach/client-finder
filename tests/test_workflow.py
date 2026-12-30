import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

from finder.config import ConfigError, load_config

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "finder.yml"
SECRET_ENV_KEYS = (
    "TOKEN_HARBOR_API_KEY", "GROQ_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
    "SMTP_USER", "SMTP_APP_PASSWORD",
)
EXPECTED_SECRETS = set(SECRET_ENV_KEYS) | {"HEALTHCHECK_PING_URL"}


def load_workflow() -> dict[str, Any]:
    data = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def find_step(workflow: dict[str, Any], name: str) -> dict[str, Any]:
    for step in workflow["jobs"]["finder"]["steps"]:
        if step.get("name") == name:
            return step
    raise AssertionError(f"workflow step not found: {name}")


def triggers(workflow: dict[str, Any]) -> dict[str, Any]:
    value = workflow.get("on", workflow.get(True))
    assert isinstance(value, dict)
    return value


class WorkflowStructureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow = load_workflow()
        self.triggers = triggers(self.workflow)
        self.steps = self.workflow["jobs"]["finder"]["steps"]

    def test_schedule_and_manual_modes(self) -> None:
        self.assertEqual(set(self.triggers), {"schedule", "workflow_dispatch"})
        self.assertEqual(self.triggers["schedule"], [{"cron": "17 * * * *"}])
        mode = self.triggers["workflow_dispatch"]["inputs"]["mode"]
        self.assertEqual(mode["type"], "choice")
        self.assertEqual(mode["options"], ["DRY_RUN", "SEED", "LIVE"])
        self.assertEqual(mode["default"], "DRY_RUN")

    def test_permissions_concurrency_and_timeout(self) -> None:
        self.assertEqual(self.workflow["permissions"], {"contents": "write"})
        concurrency = self.workflow["concurrency"]
        self.assertTrue(concurrency["group"])
        self.assertIs(concurrency["cancel-in-progress"], False)
        job = self.workflow["jobs"]["finder"]
        self.assertEqual(job["runs-on"], "ubuntu-latest")
        self.assertEqual(job["timeout-minutes"], 8)

    def test_action_majors_and_python_312(self) -> None:
        checkout = find_step(self.workflow, "Check out repository")
        self.assertEqual(checkout["uses"], "actions/checkout@v7")
        self.assertEqual(checkout["with"]["fetch-depth"], 0)
        setup = find_step(self.workflow, "Set up Python 3.12")
        self.assertEqual(setup["uses"], "actions/setup-python@v7")
        self.assertEqual(setup["with"]["python-version"], "3.12")
        self.assertEqual(setup["with"]["cache"], "pip")
        self.assertEqual(setup["with"]["cache-dependency-path"], "requirements.txt")
        install = find_step(self.workflow, "Install dependencies")
        self.assertIn("python -m pip install --requirement requirements.txt", install["run"])

    def test_state_worktree_setup_handles_existing_and_first_run(self) -> None:
        step = find_step(self.workflow, "Prepare state worktree")
        self.assertEqual(step["shell"], "bash")
        script = step["run"]
        for text in (
            "git ls-remote --exit-code --heads origin state",
            "git fetch origin refs/heads/state:refs/remotes/origin/state",
            "git worktree add --track -b state .state origin/state",
            "git worktree add --detach .state HEAD",
            "git -C .state checkout --orphan state",
            "git -C .state rm -rf -q .",
            "git -C .state commit --allow-empty",
        ):
            self.assertIn(text, script)
        self.assertLess(script.index("git ls-remote"), script.index("git worktree add --track"))
        self.assertLess(script.index("git worktree add --detach"), script.index("checkout --orphan"))

    def test_run_step_uses_state_worktree_absolute_inputs_and_mode_expression(self) -> None:
        step = find_step(self.workflow, "Run finder")
        self.assertEqual(step["working-directory"], ".state")
        env = step["env"]
        self.assertEqual(env["PYTHONPATH"], "${{ github.workspace }}")
        self.assertEqual(
            env["FINDER_MODE"],
            "${{ github.event_name == 'workflow_dispatch' && inputs.mode || vars.FINDER_MODE || 'DRY_RUN' }}",
        )
        for key in SECRET_ENV_KEYS:
            self.assertEqual(env[key], "${{ secrets.%s }}" % key)
        script = step["run"]
        self.assertIn("python -m finder", script)
        self.assertIn('--config "$GITHUB_WORKSPACE/config.yaml"', script)
        self.assertIn('--profile "$GITHUB_WORKSPACE/profile.yaml"', script)

    def test_push_step_always_runs_with_rebase_retry(self) -> None:
        step = find_step(self.workflow, "Persist state branch")
        self.assertEqual(step["id"], "push_state")
        self.assertEqual(step["if"], "always()")
        self.assertEqual(step["shell"], "bash")
        script = step["run"]
        for text in (
            "git add -A",
            "git diff --cached --quiet",
            "git commit",
            "for attempt in 1 2 3; do",
            "git fetch origin refs/heads/state:refs/remotes/origin/state",
            "git rebase origin/state",
            "git rebase --abort",
            "git push origin HEAD:refs/heads/state",
        ):
            self.assertIn(text, script)
        self.assertNotIn("--force", script)
        self.assertNotIn("push --force", script)
        self.assertIn("exit 1", script)

    def test_fallback_artifact_and_alert_only_on_push_failure(self) -> None:
        artifact = find_step(self.workflow, "Upload state fallback artifact")
        alert = find_step(self.workflow, "Alert state push failure")
        condition = "always() && steps.push_state.outcome == 'failure'"
        self.assertEqual(artifact["if"], condition)
        self.assertEqual(alert["if"], condition)
        self.assertEqual(artifact["uses"], "actions/upload-artifact@v7")
        options = artifact["with"]
        self.assertIn("github.run_id", options["name"])
        self.assertIn("github.run_attempt", options["name"])
        for path in (".state/state.json", ".state/state.backup.json", ".state/runs.jsonl"):
            self.assertIn(path, options["path"])
        self.assertEqual(options["retention-days"], 14)

        self.assertEqual(alert["env"]["TELEGRAM_BOT_TOKEN"], "${{ secrets.TELEGRAM_BOT_TOKEN }}")
        self.assertEqual(alert["env"]["TELEGRAM_CHAT_ID"], "${{ secrets.TELEGRAM_CHAT_ID }}")
        script = alert["run"]
        self.assertIn("https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage", script)
        self.assertIn('--data-urlencode "chat_id=${TELEGRAM_CHAT_ID}"', script)
        self.assertIn("state-fallback-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}", script)
        self.assertNotIn("set -x", script)

    def test_heartbeat_ping_is_optional_and_success_only(self) -> None:
        step = find_step(self.workflow, "Heartbeat ping")
        self.assertEqual(step["if"], "success()")
        self.assertEqual(step["env"]["HEALTHCHECK_PING_URL"],
                         "${{ secrets.HEALTHCHECK_PING_URL }}")
        script = step["run"]
        self.assertIn('if [ -n "${HEALTHCHECK_PING_URL:-}" ]', script)
        self.assertIn("curl --silent --show-error --fail", script)
        self.assertIn("::warning::Heartbeat ping failed.", script)

    def test_secrets_are_referenced_not_literal(self) -> None:
        text = WORKFLOW_PATH.read_text(encoding="utf-8")
        for step in self.steps:
            for key, value in (step.get("env") or {}).items():
                if key in EXPECTED_SECRETS:
                    self.assertEqual(value, "${{ secrets.%s }}" % key)
                    self.assertNotIn("echo", value)
        referenced = set(re.findall(r"\$\{\{\s*secrets\.([A-Z0-9_]+)\s*\}\}", text))
        self.assertEqual(referenced, EXPECTED_SECRETS)
        self.assertNotIn("set -x", text)
        self.assertIsNone(re.search(r"\b(gsk_[A-Za-z0-9]{10,}|ghp_[A-Za-z0-9]{10,}|"
                                    r"\d{8,10}:[A-Za-z0-9_-]{30,})\b", text))
        for line in text.splitlines():
            if line.strip().startswith("echo") and any(
                    name in line for name in EXPECTED_SECRETS | {"TOKEN", "PASSWORD"}):
                self.fail(f"echo may leak a secret: {line}")
        self.assertNotIn("upwork.com", text.lower())


class WorkflowEnvContractTests(unittest.TestCase):
    def empty_actions_env(self, mode: str) -> dict[str, str]:
        return {
            "FINDER_MODE": mode,
            "TOKEN_HARBOR_API_KEY": "",
            "GROQ_API_KEY": "",
            "TELEGRAM_BOT_TOKEN": "",
            "TELEGRAM_CHAT_ID": "",
            "SMTP_USER": "",
            "SMTP_APP_PASSWORD": "",
        }

    def test_empty_secret_env_from_actions_allows_dry_run_and_seed(self) -> None:
        for mode in ("DRY_RUN", "SEED"):
            config = load_config(ROOT / "config.yaml", env=self.empty_actions_env(mode))
            self.assertEqual(config.mode, mode)
            self.assertEqual(config.secrets.telegram_chat_id, 0)
            self.assertEqual(config.secrets.telegram_bot_token, "")

    def test_empty_chat_id_in_live_is_missing_not_malformed(self) -> None:
        with self.assertRaises(ConfigError) as caught:
            load_config(ROOT / "config.yaml", env=self.empty_actions_env("LIVE"))
        message = str(caught.exception)
        self.assertIn("TELEGRAM_BOT_TOKEN", message)
        self.assertIn("TELEGRAM_CHAT_ID", message)
        self.assertNotIn("must be numeric", message)

    def test_non_numeric_chat_id_is_still_rejected(self) -> None:
        env = self.empty_actions_env("DRY_RUN")
        env["TELEGRAM_CHAT_ID"] = "not-a-number"
        with self.assertRaises(ConfigError) as caught:
            load_config(ROOT / "config.yaml", env=env)
        self.assertIn("must be numeric", str(caught.exception))


class RepoHygieneTests(unittest.TestCase):
    def test_gitignore_covers_state_runtime_and_local_files(self) -> None:
        lines = [line.strip() for line in (ROOT / ".gitignore").read_text(
            encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
        for pattern in (".state/", "state.json", "state.backup.json",
                        "state.json.corrupt-*", "runs.jsonl", "__pycache__/",
                        "*.py[cod]", ".venv/", ".env"):
            self.assertIn(pattern, lines)

    def test_readme_and_runbook_cover_required_operations(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        runbook = (ROOT / "RUNBOOK.md").read_text(encoding="utf-8")
        for token in ("Upwork is manual-only", "DRY_RUN", "SEED", "LIVE",
                      "Quick start", "RUNBOOK.md", "python -m unittest discover -s tests",
                      "`state` branch", "atomic"):
            self.assertIn(token, readme)
        for token in (
            "private", "Read and write permissions", "contents: write",
            "FINDER_MODE", "TOKEN_HARBOR_API_KEY", "GROQ_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
            "SMTP_USER", "SMTP_APP_PASSWORD", "HEALTHCHECK_PING_URL", "SEED", "DRY_RUN",
            "LIVE", "/status", "/pause", "/resume", "/draft", "/cancel",
            "state-fallback-", "state.backup.json", "state.json.corrupt-",
            "17 * * * *", "2,000", "Upwork is manual-only", "72h",
            "Never paste secrets", "Key rotation", "fallback artifact",
            "48h", "429", "timezone",
        ):
            self.assertIn(token, runbook)
        self.assertIn("/pause", runbook)
        self.assertIn("rotate", runbook.lower())
        self.assertIn("manual-only", runbook.lower())


def find_bash() -> str | None:
    if os.name == "nt":
        roots = [os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
        for root in roots:
            for relative in ("Git/bin/bash.exe", "Git/usr/bin/bash.exe"):
                candidate = Path(root) / relative
                if candidate.exists():
                    return str(candidate)
        return None
    return shutil.which("bash")


class StateScriptExecutionTests(unittest.TestCase):
    """Run the workflow's embedded bash scripts against a temporary git remote."""

    def setUp(self) -> None:
        self.bash = find_bash()
        if not self.bash:
            self.skipTest("bash is unavailable; embedded script execution skipped")
        self.workflow = load_workflow()
        self.setup_script = find_step(self.workflow, "Prepare state worktree")["run"]
        self.push_script = find_step(self.workflow, "Persist state branch")["run"]
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)

    def tearDown(self) -> None:
        if hasattr(self, "temp"):
            self.temp.cleanup()

    def git(self, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(["git", *args], cwd=cwd, text=True,
                                capture_output=True, encoding="utf-8", errors="replace")
        if result.returncode != 0:
            self.fail(f"git {' '.join(args)} failed in {cwd}:\n{result.stdout}\n{result.stderr}")
        return result

    def run_workflow_script(self, script: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [self.bash, "-s"], cwd=cwd, input=script, text=True, capture_output=True,
            encoding="utf-8", errors="replace", timeout=60,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        if result.returncode != 0:
            self.fail(f"workflow script failed:\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}")
        return result

    def configure(self, repo: Path) -> None:
        self.git(repo, "config", "user.email", "test@example.test")
        self.git(repo, "config", "user.name", "Test")

    def test_setup_and_push_scripts_create_persist_and_rebase_state(self) -> None:
        remote = self.base / "remote.git"
        self.git(self.base, "init", "--bare", "--initial-branch=main", str(remote))
        seed = self.base / "seed"
        self.git(self.base, "clone", str(remote), str(seed))
        self.configure(seed)
        (seed / ".gitignore").write_text(".state/\nstate.json\nruns.jsonl\n", encoding="utf-8")
        (seed / "app.txt").write_text("finder\n", encoding="utf-8")
        self.git(seed, "add", ".")
        self.git(seed, "commit", "-m", "initial")
        self.git(seed, "push", "-u", "origin", "main")

        work1 = self.base / "work1"
        self.git(self.base, "clone", str(remote), str(work1))
        self.run_workflow_script(self.setup_script, work1)
        state_dir = work1 / ".state"
        self.assertTrue((state_dir / ".git").exists())
        branch = self.git(state_dir, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        self.assertEqual(branch, "state")
        self.assertEqual(self.git(work1, "status", "--porcelain").stdout.strip(), "")

        first_state = {"schema_version": 1, "seen": {"a": "2026-12-21T00:00:00Z"}}
        (state_dir / "state.json").write_text(json.dumps(first_state) + "\n", encoding="utf-8")
        (state_dir / "runs.jsonl").write_text('{"mode":"SEED"}\n', encoding="utf-8")
        self.run_workflow_script(self.push_script, work1)
        tree = self.git(remote, "ls-tree", "--name-only", "state").stdout.splitlines()
        self.assertIn("state.json", tree)
        self.assertIn("runs.jsonl", tree)

        work2 = self.base / "work2"
        self.git(self.base, "clone", str(remote), str(work2))
        self.run_workflow_script(self.setup_script, work2)
        restored = json.loads((work2 / ".state" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(restored, first_state)

        rival = self.base / "rival"
        self.git(self.base, "clone", "--branch", "state", "--single-branch",
                 str(remote), str(rival))
        self.configure(rival)
        (rival / "notes.txt").write_text("rival update\n", encoding="utf-8")
        self.git(rival, "add", "-A")
        self.git(rival, "commit", "-m", "rival state update")
        self.git(rival, "push", "origin", "state")

        second_state = {"schema_version": 1, "seen": {"a": "old", "b": "new"}}
        (work2 / ".state" / "state.json").write_text(json.dumps(second_state) + "\n",
                                                    encoding="utf-8")
        self.run_workflow_script(self.push_script, work2)
        pushed = json.loads(self.git(remote, "show", "state:state.json").stdout)
        self.assertEqual(pushed, second_state)
        tree = self.git(remote, "ls-tree", "--name-only", "state").stdout.splitlines()
        self.assertIn("notes.txt", tree)
        message = self.git(remote, "log", "-1", "--format=%s", "state").stdout.strip()
        self.assertTrue(message.startswith("chore: state update"))

        # Running again with no changes must succeed as a no-op.
        result = self.run_workflow_script(self.push_script, work2)
        self.assertIn("No state changes to commit.", result.stdout)


if __name__ == "__main__":
    unittest.main()
