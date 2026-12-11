"""Analysis report items 4-7 (2026-12-11).

4. A mission failed four times on a project whose reference was an .xlsx (REFERENCE_INPUT_UNAVAILABLE) and whose tests
   needed pandas/openpyxl the test interpreter did not have (the Builder cannot install packages).
5. The suite wrote its run records into the real runs/ folder (most of its 452 folders were test leftovers).
6. data/solomon-bridge.token was readable by every user of the Mac (-rw-r--r--).
7. Tests the AI wrote ran on this Mac with full network and file access (a conftest pip-installed from the network).
"""
import os

import pytest

from core.db_path import SOURCE_ROOT, get_runs_dir


# --------------------------------------------------------------------------------------------------- 5. runs folder
def test_run_records_written_during_tests_stay_out_of_the_real_runs_folder():
    from core.orchestrator import Orchestrator
    from core.result_manager import ResultManager

    real = SOURCE_ROOT / "runs"
    run_dir = Orchestrator._get_run_dir(Orchestrator.__new__(Orchestrator), "RUN-ISOLATION-PROBE")

    assert run_dir.parent == get_runs_dir() and real not in run_dir.parents
    assert ResultManager.run_dir("RUN-ISOLATION-PROBE") == run_dir
    assert not (real / "RUN-ISOLATION-PROBE").exists()


def test_the_director_itself_still_keeps_run_records_in_runs(monkeypatch):
    monkeypatch.delenv("DIRECTOR_TESTING")
    assert get_runs_dir() == SOURCE_ROOT / "runs"


# --------------------------------------------------------------------------------------------------- 6. token file
@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_bridge_token_file_is_readable_only_by_its_owner(tmp_path):
    import companion_server

    new = tmp_path / "new.token"
    token = companion_server.load_bridge_token(new)
    assert len(token) >= 48 and new.read_text(encoding="utf-8") == token
    assert new.stat().st_mode & 0o777 == 0o600

    old = tmp_path / "old.token"                    # a token written by an earlier version: -rw-r--r--
    old.write_text("kept-token\n", encoding="utf-8")
    old.chmod(0o644)
    assert companion_server.load_bridge_token(old) == "kept-token"
    assert old.stat().st_mode & 0o777 == 0o600


# ------------------------------------------------------------------------------------------ 4a. .xlsx reference input
def _xlsx(path, sheets):
    """A minimal real .xlsx (what Excel writes, minus styles): shared strings, numbers and inline strings."""
    import zipfile
    from xml.sax.saxutils import escape
    shared, sheet_xml = [], []
    for rows in sheets.values():
        body = []
        for r, row in enumerate(rows, 1):
            cells = []
            for c, value in enumerate(row):
                ref = f"{chr(65 + c)}{r}"
                if value is None:
                    continue
                if isinstance(value, (int, float)):
                    cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                elif value.startswith("inline:"):
                    cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(value[7:])}</t></is></c>')
                else:
                    shared.append(value)
                    cells.append(f'<c r="{ref}" t="s"><v>{len(shared) - 1}</v></c>')
            body.append(f'<row r="{r}">{"".join(cells)}</row>')
        sheet_xml.append('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                         f'<sheetData>{"".join(body)}</sheetData></worksheet>')
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets>' + "".join(
            f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(sheets, 1))
            + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(
                       f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml" Type="{rel}/worksheet"/>'
                       for i in range(1, len(sheets) + 1)) + "</Relationships>")
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="{main}">' + "".join(
            f"<si><t>{escape(s)}</t></si>" for s in shared) + "</sst>")
        for i, xml in enumerate(sheet_xml, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", xml)
    return path


def test_xlsx_reference_is_given_to_the_builder_as_text(tmp_path):
    from core.builder_context import referenced_documents
    from schemas.order import OrderSchema

    book = _xlsx(tmp_path / "징수 현황.xlsx", {"현황": [["성명", "금액", "비고"], ["홍길동", 1500, None],
                                                       ["inline:김철수", 2000.5, "체납"]],
                                                "요약": [["합계", 3500.5]]})
    docs = referenced_documents(OrderSchema(goal="변상금 앱", reference_paths=[str(book)]))

    text = docs[str(book)]
    assert "## 현황" in text and "## 요약" in text
    assert "성명\t금액\t비고" in text
    assert "홍길동\t1500\t" in text                       # the empty column keeps its place
    assert "김철수\t2000.5\t체납" in text and "합계\t3500.5" in text


def test_a_large_xlsx_is_shortened_instead_of_refused(tmp_path):
    from core.builder_context import referenced_documents
    from schemas.order import OrderSchema

    rows = [["번호", "내용"]] + [[i, "가" * 40] for i in range(6000)]
    book = _xlsx(tmp_path / "big.xlsx", {"전체": rows})
    text = referenced_documents(OrderSchema(goal="g", reference_paths=[str(book)]))[str(book)]

    assert len(text) <= 100_000
    assert "번호\t내용" in text and "생략" in text.splitlines()[-1]


# --------------------------------------------------------------- 4b. a package the test interpreter lacks stops early
@pytest.mark.parametrize("files,output,expected", [
    ({"requirements.txt": "pandas>=2.0\nopenpyxl>=3.1\n"},
     "E   ModuleNotFoundError: No module named 'pandas'\nE   ModuleNotFoundError: No module named 'openpyxl'", ["openpyxl", "pandas"]),
    ({"requirements.txt": "pandas>=2.0\n"}, "ModuleNotFoundError: No module named 'pandsa'", []),     # a typo: repairable
    ({"pyproject.toml": '[project]\nname = "x"\ndependencies = ["PyYAML>=6", "scikit-learn"]\n'},
     "No module named 'yaml'\nNo module named 'sklearn.linear_model'", ["sklearn", "yaml"]),
    ({}, "ModuleNotFoundError: No module named 'pandas'", []),                                     # nothing declared
])
def test_missing_declared_packages(tmp_path, files, output, expected):
    from core.test_environment import missing_declared_packages
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    assert missing_declared_packages(output, str(tmp_path)) == expected


def test_a_declared_package_missing_from_the_test_python_goes_to_the_user_without_repairs(tmp_path, monkeypatch):
    """Real mission MSN-261110154306: pandas/openpyxl were in requirements.txt but not in the Python running the tests;
    the Builder cannot install packages, so three automatic repairs failed the same way."""
    from pathlib import Path
    from tests.test_v0234_resume_parity import _mock_orch
    from schemas.builder_result import BuilderResultSchema
    from schemas.decision import DecisionSchema
    from schemas.order import OrderSchema
    from schemas.review_result import ReviewResultSchema

    orch = _mock_orch(bootstrap={'enabled': True}, autonomy={'enabled': True, 'max_repairs': 3},
                      verification={'test_command': 'python -m pytest tests/'})
    builds = []

    def build(order, worktree_path, builder_fn=None):
        root = Path(worktree_path)
        builds.append(1)
        (root / 'feature.py').write_text('import director_probe_missing_pkg\n')
        (root / 'tests/test_feature.py').write_text('import feature\ndef test_feature(): assert feature\n')
        return BuilderResultSchema(status='COMPLETED', files_modified=['feature.py', 'tests/test_feature.py'],
                                   summary='built')
    monkeypatch.setattr(orch.builder, 'run', build)
    monkeypatch.setattr(orch, '_claim_trial_for', lambda *a: None)
    monkeypatch.setattr(orch, '_record_provider_success', lambda *a: None)
    monkeypatch.setattr(orch, 'run_reviewer_with_failover', lambda rid, o, v, *a: (ReviewResultSchema(
        verdict='changes_required', p1=['tests fail'], summary='review'), None))
    monkeypatch.setattr(orch, 'run_decision_with_failover', lambda rid, o, b, v, *a: (DecisionSchema(
        decision='FAIL', rationale='tests fail', next_steps=['fix']), None))
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'requirements.txt').write_text('director_probe_missing_pkg>=1.0\n')   # declared by the project
    order = OrderSchema(goal='feature', allowed_paths=['feature.py', 'tests/**'])

    outcome = orch.run(str(project), order.goal, order=order)

    assert outcome['final_state'] == 'HUMAN_REQUIRED'
    assert len(builds) == 1 and not orch._load_json(outcome['run_id'], 'repair_history.json')
    detail = " ".join((t["details"] or "") for t in orch.sm.get_transitions(outcome['run_id']))
    assert 'TEST_ENVIRONMENT_MISSING_PACKAGES' in detail and 'director_probe_missing_pkg' in detail and '.venv' in detail


# --------------------------------------------------------------------------- 7. verification runs inside a sandbox
_PROBE = r'''
import errno, os, pathlib, socket, sys, tempfile
pathlib.Path("inside.txt").write_text("ok")                       # the work folder: allowed
tempfile.NamedTemporaryFile().close()                             # temp: allowed
try:
    pathlib.Path(sys.argv[1]).write_text("x"); print("outside: written")
except OSError as exc:
    print("outside: blocked", exc.errno == errno.EPERM)
server = socket.socket(); server.bind(("127.0.0.1", 0)); server.listen()
socket.create_connection(server.getsockname(), timeout=5).close(); print("localhost: ok")
try:
    socket.create_connection(("192.0.2.1", 9), timeout=3).close(); print("internet: connected")
except OSError as exc:
    print("internet: blocked", exc.errno == errno.EPERM)
'''


@pytest.mark.skipif(not os.path.exists("/usr/bin/sandbox-exec"), reason="macOS sandbox")
def test_sandboxed_verification_blocks_the_internet_and_writes_outside_the_work_folder(tmp_path):
    import uuid
    from pathlib import Path
    from core.verifier import Verifier

    work = tmp_path / "wt"
    work.mkdir()
    (work / "probe.py").write_text(_PROBE, encoding="utf-8")
    outside = Path.home() / f".director-sandbox-probe-{uuid.uuid4().hex}"
    try:
        result = Verifier._execute_cmd(["python", "probe.py", str(outside)], work, timeout=60, sandbox=True)
        assert not outside.exists()
    finally:
        outside.unlink(missing_ok=True)

    assert result["passed"], result["output"]
    assert (work / "inside.txt").read_text() == "ok"
    assert "outside: blocked True" in result["output"]
    assert "localhost: ok" in result["output"]
    assert "internet: blocked True" in result["output"]


@pytest.mark.skipif(not os.path.exists("/usr/bin/sandbox-exec"), reason="macOS sandbox")
def test_a_failure_inside_the_sandbox_says_so(tmp_path):
    from core.verifier import Verifier

    result = Verifier._execute_cmd(["python", "-c", "raise SystemExit(1)"], tmp_path, timeout=60, sandbox=True)

    assert not result["passed"] and "샌드박스" in result["output"] and "verification.sandbox" in result["output"]
    assert result["command"] == "python -c raise SystemExit(1)"            # the command as configured, unwrapped


@pytest.mark.parametrize("verification,expected", [({}, True), ({"sandbox": False}, False)])
def test_the_director_verifies_in_the_sandbox_unless_turned_off(monkeypatch, verification, expected):
    from core.verifier import Verifier
    from tests.test_v0234_resume_parity import _mock_orch

    seen = {}
    monkeypatch.setattr(Verifier, "verify", classmethod(lambda cls, **kw: seen.update(kw) or {"passed": True}))
    orch = _mock_orch(verification=dict(verification, test_command="python -m pytest tests/"))
    orch._verify("RUN-SANDBOX-PROBE", "/nonexistent-worktree")

    assert seen["sandbox"] is expected
