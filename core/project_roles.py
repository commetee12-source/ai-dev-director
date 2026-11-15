"""Project role preferences and the routing state persisted with each mission."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from core.db_path import get_db_path
from core.provider_manager import ErrorCategory
from core.role_settings import DOMAINS

ROLES = ("head", "builder", "reviewer")
PROVIDER_ERRORS = {ErrorCategory.AUTH, ErrorCategory.QUOTA, ErrorCategory.TIMEOUT,
                   ErrorCategory.PROVIDER_UNAVAILABLE}


def validate(policy):
    if not isinstance(policy, dict) or set(policy) != set(ROLES):
        raise ValueError("세 역할의 기본 AI와 대체 순서를 지정하세요.")
    for candidates in policy.values():
        if (not isinstance(candidates, list) or not candidates
                or any(not isinstance(p, str) or p not in DOMAINS for p in candidates)
                or len(set(candidates)) != len(candidates)):
            raise ValueError("각 역할에는 서로 다른 AI를 우선순위대로 지정하세요.")
    return policy


def project_policy(project, *, save=False, policy=None):
    key = str(Path(project).resolve())
    if save and policy is not None:
        validate(policy)
    with sqlite3.connect(get_db_path()) as db:
        if save:
            db.execute("CREATE TABLE IF NOT EXISTS project_roles (project TEXT PRIMARY KEY, policy TEXT NOT NULL)")
            if policy is None:
                db.execute("DELETE FROM project_roles WHERE project = ?", (key,))
            else:
                db.execute("INSERT OR REPLACE INTO project_roles VALUES (?, ?)", (key, json.dumps(policy)))
            return policy
        if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'project_roles'").fetchone() is None:
            return None
        row = db.execute("SELECT policy FROM project_roles WHERE project = ?", (key,)).fetchone()
        return validate(json.loads(row[0])) if row else None


class RolePaused(Exception):
    """Preserve the pipeline checkpoint while waiting for an operator decision."""


class MissionRoles:
    def __init__(self, mission, persist):
        self.policy = mission["role_policy"]
        self.state = mission.setdefault("role_state", {})
        self.persist = persist

    def call(self, orch, role, stage, invoke, failure=None, run_id=None):
        pm = orch.pm
        retry_role = self.state.get("retry_role")
        if retry_role == role:
            pm.check_health(force=True)
            self.state.pop("retry_role")
        else:
            pm.check_health()
        pm.mark_trial_candidates()
        candidates = self.policy[role]
        approved = self.state.get("approved", {}).get(role, [])
        rejected = self.state.get("rejected", {}).get(role, [])
        available = set(pm.usable_domains())
        primary = DOMAINS[candidates[0]]
        status = pm.status_map.get(primary)
        reason = "지정된 AI를 사용할 수 없습니다."
        if status:
            reason += f" ({primary}: {status.value})"
        for provider in candidates + approved:
            domain = DOMAINS[provider]
            if domain not in available:
                continue
            agent = orch.select_mission_agent(role, provider)
            if not orch._provider_ready(agent, run_id or "CHAT", stage, orch.role_logger):
                available.discard(domain)
                continue
            previous = self.state.setdefault("assigned", {}).get(role, candidates[0])
            if previous != provider:
                self.state.setdefault("events", []).append({
                    "role": role, "stage": stage, "from": previous, "to": provider,
                    "reason": "기본 AI 복구" if provider == candidates[0] else reason, "run_id": run_id,
                    "at": datetime.now(timezone.utc).isoformat(),
                })
            self.state["assigned"][role] = provider
            self.state.pop("pending", None)
            self.persist()
            try:
                result = invoke(agent)
            except Exception as exc:
                error = str(exc)
                if pm.classify_error(error) not in PROVIDER_ERRORS:
                    raise
            else:
                error = failure(result, agent) if failure else None
                if not error or pm.classify_error(error) not in PROVIDER_ERRORS:
                    orch._record_provider_success(agent)
                    return result
            reason = error[:300]
            pm.parse_cli_error(domain, error)
            available.discard(domain)

        proposed = next((p for p, domain in DOMAINS.items() if domain in available
                         and p not in candidates + approved + rejected), None)
        self.state["pending"] = {"id": uuid4().hex, "role": role, "stage": stage,
                                 "provider": proposed, "reason": reason}
        raise RolePaused(f"{role.upper()} · {reason}")

    def record_review(self, run_id, roles):
        self.state.setdefault("reviews", {})[run_id] = roles
        self.persist()

    @staticmethod
    def decide(state, action, request_id):
        pending = state.get("pending")
        if not pending or request_id != pending["id"]:
            raise ValueError("이미 처리된 요청입니다. 최신 미션 상태를 확인하세요.")
        provider = pending["provider"]
        if action == "retry":
            if provider:
                raise ValueError("먼저 대체 AI 제안에 응답하세요.")
            state["retry_role"] = pending["role"]
        elif action in ("approve", "reject") and provider:
            key = "approved" if action == "approve" else "rejected"
            state.setdefault(key, {}).setdefault(pending["role"], []).append(provider)
        else:
            raise ValueError("현재 상태에 적용할 수 없는 응답입니다.")
        state.pop("pending")
