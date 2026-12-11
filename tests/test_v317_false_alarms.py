"""v3.1.7 — false alarms (2026-12-11): ways the Director failed or stopped work that should have gone on.

1. A minor (P2) review note that only used the word "remove"/"delete" turned the reviewer's PASS into FAIL.
   RUN-261110154340: verdict pass, no P0/P1, and one P2 describing intended app behaviour ("... removes both. This is
   documented and intended") cost the mission a milestone. Only a report that EXISTING code/tests/behaviour was
   removed still blocks a PASS.
2. Ordinary chat requests that contain a stop word ('중단된 작업 다시 시작해줘', '정지 버튼 만들어줘', 'add a stop
   button') were taken as the 작업 정지 command and stopped the running mission.
3. Stopping one mission killed every AI CLI the Director had running, including other projects' missions.
4. Verification could judge the code as it was before the Builder's change: the baseline test run cached bytecode,
   and a fix written in the same second with the same size (x * 3 -> x * 2) was verified with that stale cache.
   test_failures_head_keeps_building_on_do_not_end_the_mission failed this way whenever it ran on its own.
"""
import logging
import os
import sys
import threading
import time
import types

import psutil
import pytest

import dashboard_server as d
from core.mission import MissionRunner, MissionStore
from core.process_runner import ProcessTreeRunner, active_processes
from core.state_machine import State
from core.verifier import Verifier
from schemas.decision import DecisionSchema
from schemas.review_result import ReviewResultSchema
from tests.test_v0234_resume_parity import _mock_orch


# ------------------------------------------------------------------ 1. final PASS gate vs. minor review notes

# Verbatim P2 findings from real runs that were NOT about losing existing behaviour.
REAL_MINOR_NOTES = [
    "src/data_loader.py merge_sources(): an upload replaces repository files by base name only. If the repo has two "
    "different workbooks with the same file name in different folders (for example 자료/2025/현황.xlsx and "
    "자료/2026/현황.xlsx), uploading 현황.xlsx removes both. This is documented and intended, but the dashboard caption "
    "should name the repo files that were replaced so the user can see it.",
    "The 'Darwin Python 3.12.15 가상환경' prerequisite is not backed by anything in the repo or the ORDER. Remove it or "
    "point to its source, because conftest only accepts a .venv whose major.minor matches the running interpreter.",
]
# Suggestions to remove something, and removals of the Builder's own temporary code, are not lost behaviour.
OTHER_MINOR_NOTES = [
    "The existing debug print in app.py should be removed.",
    "Consider deleting the commented-out block in utils.py.",
    "The temporary log line added in round 1 was removed; a regression test for the parser would help.",
    "기존 로그 코드를 제거한다면 더 깔끔합니다.",
    "기존 임시 파일은 삭제되어야 합니다.",
]
LOSS_REPORTS = [
    "The existing test test_add_negative was removed from tests/test_calc.py.",
    "parse_header() was deleted without allowed_deletions permission.",
    "기존 함수 parse_date 가 삭제되었습니다.",
]


def _orch(head_proxy: bool):
    return _mock_orch(autonomy={"enabled": head_proxy, "head_proxy": head_proxy, "max_repairs": 0})


def _gate(orch, p2):
    decision = DecisionSchema(decision="PASS", rationale="tests and review green", next_steps=[])
    review = ReviewResultSchema(verdict="pass", p2=[p2], summary="Every acceptance criterion is covered.")
    return orch.apply_final_pass_gate(decision, review, logging.getLogger("t"))


@pytest.mark.parametrize("head_proxy", [True, False])
@pytest.mark.parametrize("note", REAL_MINOR_NOTES + OTHER_MINOR_NOTES)
def test_minor_note_that_mentions_removal_keeps_the_reviewer_pass(head_proxy, note):
    assert _gate(_orch(head_proxy), note) == State.PASS


@pytest.mark.parametrize("head_proxy,blocked", [(True, State.FAIL), (False, State.HUMAN_REQUIRED)])
@pytest.mark.parametrize("note", LOSS_REPORTS)
def test_report_of_removed_existing_code_still_blocks_pass(head_proxy, blocked, note):
    assert _gate(_orch(head_proxy), note) == blocked


# ------------------------------------------------------------------ 2. chat: what counts as the 작업 정지 command

@pytest.mark.parametrize("msg", [
    "중단된 작업 다시 시작해줘",      # resume the stopped task
    "중단한 작업 이어서 해줘",
    "정지 버튼 만들어줘",             # build a stop button
    "add a stop button",
    "중단 로직 고쳐줘",               # fix the stop logic
    "테스트 실패하면 멈추게 만들어줘",  # a behaviour to build
    "make it halt when a test fails",
    "그만큼 더 늘려줘",               # 'that much', not 'stop'
    "왜 중단됐어?",                   # asks about a stop that happened
    "don't stop the mission",
])
def test_ordinary_request_with_a_stop_word_is_not_the_stop_command(msg):
    assert d.is_stop_request(msg) is False


@pytest.mark.parametrize("msg", ["작업 중지해줘", "stop everything", "다 멈춰", "abort", "중단해", "지금 작업 그만둬"])
def test_stop_command_is_still_recognised(msg):
    assert d.is_stop_request(msg) is True


# ------------------------------------------------------------------ 3. stopping one mission stops only its AI processes

def _save_running(store, mission_id, tmp_path):
    store.save({"mission_id": mission_id, "project_path": str(tmp_path / mission_id), "goal": "g", "status": "RUNNING",
                "steps": [], "max_steps": 3, "max_consecutive_failures": 3, "owner_pid": None}, force=True)


def _wait_for_cli(tag, timeout=15.0):
    """pid of the running CLI stand-in whose command line carries `tag`."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for pid in active_processes():
            try:
                if tag in " ".join(psutil.Process(pid).cmdline()):
                    return pid
            except psutil.Error:
                continue
        time.sleep(0.05)
    raise AssertionError(f"no running CLI for {tag}")


def test_stopping_one_mission_leaves_another_missions_cli_running(tmp_path, monkeypatch):
    store = MissionStore(tmp_path)
    for mission_id in ("MSN-A", "MSN-B"):
        _save_running(store, mission_id, tmp_path)
    monkeypatch.setattr(d, "MissionStore", lambda: store)
    monkeypatch.setattr(d, "active_session_id", lambda: "s")
    monkeypatch.setattr(d, "invalidate_status_cache", lambda: None)
    monkeypatch.setattr(d, "ChatManager", lambda: types.SimpleNamespace(add_message=lambda *a, **k: None))

    def advance(mission):
        # the mission step is busy in an AI CLI call (a sleeping stand-in, launched like every real CLI)
        ProcessTreeRunner.run(argv=[sys.executable, "-c", f"import time; time.sleep(60)  # {mission['mission_id']}"],
                              timeout=90)
        fresh = store.load(mission["mission_id"])
        if fresh["status"] == "RUNNING":
            fresh["status"] = "DONE"
            store.save(fresh)
        return fresh

    runner = MissionRunner(lambda: None, store=store)
    runner._advance = advance
    threads = [threading.Thread(target=runner.run, args=(m,), daemon=True) for m in ("MSN-A", "MSN-B")]
    try:
        for t in threads:
            t.start()
        pid_a, pid_b = _wait_for_cli("MSN-A"), _wait_for_cli("MSN-B")

        out = d.stop_missions("test", "MSN-A")

        assert out["missions"] == ["MSN-A"]
        assert out["killed"] == [pid_a]
        assert psutil.pid_exists(pid_b) and pid_b in active_processes()
        assert store.load("MSN-B")["status"] == "RUNNING"
    finally:
        ProcessTreeRunner.kill_active()
        for t in threads:
            t.join(10)
    assert store.load("MSN-A")["status"] == "STOPPED"


# ------------------------------------------------------------------ 4. verification judges the code as it is now

def test_verification_runs_the_code_as_it_is_now_not_the_baseline_runs_bytecode(tmp_path):
    (tmp_path / "tests").mkdir()
    feature = tmp_path / "feature.py"
    feature.write_text("def double(x):\n    return x * 3\n", encoding="utf-8")
    (tmp_path / "tests" / "test_feature.py").write_text(
        "from feature import double\n\ndef test_double():\n    assert double(3) == 6\n", encoding="utf-8")
    cmd = "python -m pytest tests/"
    baseline = Verifier.verify(str(tmp_path), test_cmd=cmd, git_checks=False)        # baseline gate, before the Builder
    assert baseline["passed"] is False

    before = feature.stat()
    feature.write_text("def double(x):\n    return x * 2\n", encoding="utf-8")     # the Builder's fix ...
    os.utime(feature, ns=(before.st_atime_ns, before.st_mtime_ns))     # ... written within the same second, same size
    assert feature.stat().st_size == before.st_size

    result = Verifier.verify(str(tmp_path), test_cmd=cmd, git_checks=False)
    assert result["passed"] is True, result["test"]["output"]
