"""Drive the project policy through dashboard intake and the resumable pipeline."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import dashboard_server as dashboard
from core.chat_manager import ChatManager
from core.mission import MissionRunner, MissionStore
from core.orchestrator import Orchestrator
from core.project_roles import project_policy
from core.provider_manager import ProviderStatus
from core.state_machine import State
from schemas.builder_result import BuilderResultSchema
from schemas.decision import DecisionSchema
from schemas.order import OrderSchema
from schemas.review_result import ReviewResultSchema
from tests.test_v0231_chat_stabilization import inline_threads, make_git_project
from tests.test_v301_companion_http import http_server, request

pytestmark = pytest.mark.head_proxy

SAME = {role: ["openai"] for role in ("head", "builder", "reviewer")}
ORDER = OrderSchema(goal="Update app", allowed_paths=["src/app.py"])


def install_agents(monkeypatch, tmp_path, outages, calls, on_call=lambda *_: None):
    def agent(provider):
        def call(stage, result):
            calls.append((stage, provider))
            on_call(stage, provider)
            if (stage, provider) in outages:
                raise RuntimeError("usage limit reached")
            return result

        def build(order, worktree, builder_fn=None):
            result = call("build", BuilderResultSchema(status="COMPLETED", files_modified=["src/app.py"], commands_run=[], summary="Updated app"))
            Path(worktree, "src", "app.py").write_text("x = 2\n")
            return result

        return SimpleNamespace(
            provider=provider, executable=None, last_execution_info={"exit_code": 0},
            chat=lambda *_: call("chat", {"type": "DEV_TASK", "order": ORDER.model_dump(), "message": "Ready"}),
            run=build,
            review=lambda *_, **__: call("review", ReviewResultSchema(verdict="pass", summary="OK")),
            decide=lambda *_, **__: call("decide", DecisionSchema(decision="PASS", rationale="OK")),
            plan_next=lambda *_, **__: call("plan", {"status": "DONE", "summary": "Finished"}),
        )

    for role, default in (("head", "openai"), ("builder", "antigravity"), ("reviewer", "claude")):
        monkeypatch.setattr(Orchestrator, "_init_" + role, lambda _, p=None, d=default: agent(p or d))
    def run_dir(_, run_id):
        path = tmp_path / "run-output" / run_id
        (path / "logs").mkdir(parents=True, exist_ok=True)
        return path
    monkeypatch.setattr(Orchestrator, "_get_run_dir", run_dir)
    config = {"builder": {"mode": "proposal"}, "autonomy": {"enabled": True, "head_proxy": True,
                                                            "auto_apply": "off"}}
    monkeypatch.setattr(dashboard, "load_config", lambda: config)
    return config


def test_one_available_ai_runs_separate_build_and_review(monkeypatch, tmp_path, provider_state):
    calls = []
    install_agents(monkeypatch, tmp_path, set(), calls)
    inline_threads(monkeypatch)
    provider_state(ANTHROPIC="AUTH_FAILED", GOOGLE="QUOTA_EXHAUSTED")
    dashboard._ensure_schema()
    with make_git_project() as project:
        project_policy(project, save=True, policy=SAME)
        ChatManager().set_project(dashboard.active_session_id(), project)
        assert dashboard.build_status_payload()["system_mode"] == "NORMAL"
        dashboard.handle_chat_message("Update the app")
        mission, = MissionStore().all()
        assert mission["status"] == "DONE"
        assert calls == [(step, "openai") for step in ("chat", "build", "review", "decide", "plan")]
        view = dashboard.mission_view(mission)
        assert view["steps"][0]["review_roles"]["same_ai"]
        assert "동일 AI 검수" in mission["steps"][0]["result"]["head_rationale"]


def test_outside_approval_and_retry_resume_same_checkpoint(monkeypatch, tmp_path):
    calls = []
    config = install_agents(monkeypatch, tmp_path, {("review", "openai")}, calls)
    inline_threads(monkeypatch)
    runner = MissionRunner(lambda: Orchestrator(config), MissionStore())
    with make_git_project() as project:
        policy = {**SAME, "head": ["openai", "claude"]}
        project_policy(project, save=True, policy=policy)
        started = dashboard.start_goal_mission(project, "Update the app")
        mission_id = started["mission_id"]
        blocked = runner.store.load(mission_id)
        run_id = blocked["steps"][0]["run_id"]
        assert blocked["status"] == "BLOCKED"
        assert Orchestrator(config).sm.get_run(run_id)["current_state"] == State.REVIEWING
        with pytest.raises(ValueError, match="미션에서 재개"):
            Orchestrator(config).resume(run_id)
        first = blocked["role_state"]["pending"]
        assert first["provider"] == "claude"
        # Settings changed after this mission started must not change its candidates.
        project_policy(project, save=True, policy={**SAME, "reviewer": ["antigravity"]})
        assert dashboard.decide_mission_role(mission_id, "reject", first["id"])["status"] == "resumed"
        second = runner.store.load(mission_id)["role_state"]["pending"]
        assert second["provider"] == "antigravity"
        assert dashboard.decide_mission_role(mission_id, "approve", first["id"])["status"] == "error"
        Orchestrator(config).pm.set_status("ANTHROPIC", ProviderStatus.AUTH_FAILED)
        assert dashboard.decide_mission_role(mission_id, "approve", second["id"])["status"] == "resumed"
        decision_pause = runner.store.load(mission_id)
        assert decision_pause["status"] == "BLOCKED"
        assert decision_pause["role_state"]["pending"]["role"] == "head"
        assert Orchestrator(config).sm.get_run(run_id)["current_state"] == State.DECIDING
        pending = decision_pause["role_state"]["pending"]
        assert pending["provider"] == "antigravity"
        assert dashboard.decide_mission_role(mission_id, "reject", pending["id"])["status"] == "resumed"
        retry = runner.store.load(mission_id)["role_state"]["pending"]
        assert retry["provider"] is None
        Orchestrator(config).pm.set_status("OPENAI", ProviderStatus.HEALTHY)
        assert dashboard.decide_mission_role(mission_id, "retry", retry["id"])["status"] == "resumed"
        done = runner.store.load(mission_id)
        assert done["status"] == "DONE"
        assert done["role_policy"] == policy
        assert done["steps"][0]["run_id"] == run_id
        assert calls.count(("build", "openai")) == 1
        assert ("review", "antigravity") in calls
        assert ("decide", "openai") in calls


def test_project_policy_http_scopes_writes_to_selected_project(http_server):
    headers = {"X-Solomon-Bridge": "test-token", "Content-Type": "application/json"}
    with make_git_project() as first, make_git_project() as second:
        ChatManager().set_project(dashboard.active_session_id(), first)
        endpoint = "/ops/project-roles"
        payload = json.dumps({"project": first, "policy": SAME})
        assert request(http_server, "POST", endpoint, payload)[0] == 403
        assert request(http_server, "POST", endpoint, payload, headers)[0] == 200
        repeated = {**SAME, "head": ["openai", "openai"]}
        invalid = json.dumps({"project": first, "policy": repeated})
        assert request(http_server, "POST", endpoint, invalid, headers)[0] == 400
        status, body = request(http_server, "GET", "/ops/roles")
        assert status == 200 and json.loads(body)["project_policy"] == SAME
        ChatManager().set_project(dashboard.active_session_id(), second)
        assert request(http_server, "POST", endpoint, payload, headers)[0] == 400
        assert project_policy(second) is None
        assert project_policy(first) == SAME


def test_ranked_fallback_returns_to_primary_at_next_head_stage(monkeypatch, tmp_path):
    calls = []
    def restore_primary(stage, provider):
        if (stage, provider) == ("build", "antigravity"):
            Orchestrator(config).pm.record_success("OPENAI")

    config = install_agents(monkeypatch, tmp_path, {("chat", "openai")}, calls, restore_primary)
    inline_threads(monkeypatch)
    policy = {"head": ["openai", "antigravity", "claude"], "builder": ["antigravity"],
              "reviewer": ["claude"]}
    with make_git_project() as project:
        project_policy(project, save=True, policy=policy)
        result = dashboard.start_goal_mission(project, "Update the app")
        mission = MissionStore().load(result["mission_id"])
        assert mission["status"] == "DONE"
        assert calls == [("chat", "openai"), ("chat", "antigravity"), ("build", "antigravity"),
                         ("review", "claude"), ("decide", "openai"), ("plan", "openai")]
        assert [(event["from"], event["to"]) for event in mission["role_state"]["events"]] == [
            ("openai", "antigravity"), ("antigravity", "openai"),
        ]
