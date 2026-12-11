"""macOS launcher app: AI DEV DIRECTOR.app starts the Director from its repo with one click (Dock, Launchpad, Spotlight).

The launcher is run for real here, against a fake repo (path with a space and an apostrophe) whose python and the
osascript alert are stubs: no server starts and no alert window appears.

macOS ends everything an app started when that app exits, even in a new session (2026-12-11: the server the app had
just started answered one page and was gone a second later). So the app has macOS start the server as a separate,
hidden server app whose own process is the server, and that app outlives the launcher."""
import os
import plistlib
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import mac_companion, make_mac_app

ROOT = Path(__file__).resolve().parents[1]
SERVER_APP = Path("Contents") / "Helpers" / "AI DEV DIRECTOR Server.app"

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS app bundle")

RECORDER = '#!/bin/zsh\nprint -r -- "$PWD|$*" >> {log}\n{tail}\n'


def _stub(path, log, tail="exit 0"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(RECORDER.format(log=f"'{log}'", tail=tail), encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "my dir's repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "mac_companion.py").write_text("", encoding="utf-8")
    calls, alerts = tmp_path / "python.log", tmp_path / "alerts.log"
    _stub(repo / ".venv" / "bin" / "python", calls)
    _stub(tmp_path / "stubs" / "osascript", alerts)
    return {"repo": repo, "calls": calls, "alerts": alerts, "apps": tmp_path / "Apps",
            "run_env": {"HOME": str(tmp_path), "PATH": f"{tmp_path / 'stubs'}:/usr/bin:/bin"}}


def _launch(app, run_env):
    return subprocess.run([str(app / "Contents" / "MacOS" / "launcher")], env=run_env, capture_output=True,
                          text=True, timeout=30)


def _read(path):
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_built_app_starts_the_director_from_its_repo(env):
    app = make_mac_app.build_app(env["repo"], env["apps"], icon=False)

    assert app == env["apps"] / "AI DEV DIRECTOR.app"
    info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert info["CFBundleExecutable"] == "launcher"
    assert info["CFBundlePackageType"] == "APPL"
    assert info["CFBundleName"] == "AI DEV DIRECTOR"
    assert info["CFBundleIdentifier"] == "local.aidev.director"
    assert os.stat(app / "Contents" / "MacOS" / "launcher").st_mode & stat.S_IXUSR

    out = _launch(app, env["run_env"])

    assert out.returncode == 0, out.stderr
    assert _read(env["calls"]).splitlines() == [
        f"{env['repo']}|scripts/mac_companion.py start --server-app {app / SERVER_APP}"]
    assert _read(env["alerts"]) == ""


def test_server_app_is_hidden_and_runs_the_director_in_the_foreground(env):
    app = make_mac_app.build_app(env["repo"], env["apps"], icon=False)
    server = app / SERVER_APP

    info = plistlib.loads((server / "Contents" / "Info.plist").read_bytes())
    assert info["LSBackgroundOnly"] is True                     # no Dock icon, no menu bar
    assert info["CFBundleIdentifier"] == "local.aidev.director.server"
    out = subprocess.run([str(server / "Contents" / "MacOS" / info["CFBundleExecutable"])], env=env["run_env"],
                         capture_output=True, text=True, timeout=30)

    assert out.returncode == 0, out.stderr
    assert _read(env["calls"]).splitlines() == [f"{env['repo']}|scripts/mac_companion.py serve"]


def test_start_from_the_app_has_macos_launch_the_server_app(monkeypatch):
    calls, answers = [], iter([None, None, {"solomon_url": "u", "csrf": "t"}])
    monkeypatch.setattr(mac_companion, "state", lambda: next(answers))
    monkeypatch.setattr(mac_companion.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(mac_companion.subprocess, "Popen",
                        lambda *a, **kw: pytest.fail("a child of the app ends when the app does"))
    monkeypatch.setattr(mac_companion.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(mac_companion.sys, "argv", ["mac_companion.py", "start", "--server-app", "/A.app/S.app"])

    mac_companion.main()

    # -n: a new server app even while an old one is still finishing a system stop.
    assert calls == [["open", "-n", "-g", "-j", "/A.app/S.app"], ["open", mac_companion.URL]]


def test_serve_becomes_the_server_process_with_logs_in_data(tmp_path):
    """The server app's process must be the server itself: a child would end with it."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "mac_companion.py", repo / "scripts")
    (repo / "companion.json").write_text('{"port": 1}', encoding="utf-8")
    (repo / "companion_server.py").write_text(
        "import os, sys\nprint('pid', os.getpid(), os.environ['PATH'])\nprint('to err', file=sys.stderr)\n",
        encoding="utf-8")

    proc = subprocess.Popen([sys.executable, str(repo / "scripts" / "mac_companion.py"), "serve"], cwd=tmp_path,
                            env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    stdout, stderr = proc.communicate(timeout=30)

    assert proc.returncode == 0, stderr
    log = _read(repo / "data" / "companion.log")
    assert log.startswith(f"pid {proc.pid} ")
    path = log.split()[2].split(os.pathsep)
    assert path[:2] == [str(repo / ".venv" / "bin"), str(tmp_path / ".local" / "bin")]
    assert _read(repo / "data" / "companion.err") == "to err\n"


def test_app_alerts_when_its_repo_is_gone(env, tmp_path):
    app = make_mac_app.build_app(env["repo"], env["apps"], icon=False)
    env["repo"].rename(tmp_path / "moved")

    out = _launch(app, env["run_env"])

    assert out.returncode != 0
    alert = _read(env["alerts"])
    assert "저장소를 찾을 수 없습니다" in alert and str(env["repo"]) in alert


def test_app_alerts_with_the_reason_when_start_fails(env):
    reason = "RuntimeError: 서버 실행 실패: data/companion.err 파일을 확인하세요."
    _stub(env["repo"] / ".venv" / "bin" / "python", env["calls"],
          tail=f"print 'Traceback (most recent call last):'\nprint '{reason}'\nexit 1")
    app = make_mac_app.build_app(env["repo"], env["apps"], icon=False)

    out = _launch(app, env["run_env"])

    assert out.returncode != 0
    assert reason in _read(env["alerts"])


def test_rebuilding_replaces_the_old_app(env):
    app = make_mac_app.build_app(env["repo"], env["apps"], icon=False)
    (app / "Contents" / "stale.txt").write_text("old", encoding="utf-8")

    again = make_mac_app.build_app(env["repo"], env["apps"], icon=False)

    assert again == app and not (app / "Contents" / "stale.txt").exists()
    assert (app / "Contents" / "MacOS" / "launcher").exists()


def test_default_destination_falls_back_to_home_applications(tmp_path, monkeypatch):
    monkeypatch.setattr(make_mac_app.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(make_mac_app.os, "access", lambda path, mode: False)

    dest = make_mac_app.default_destination()

    assert dest == tmp_path / "Applications" and dest.is_dir()


def test_icon_is_a_real_icns(tmp_path):
    icns = tmp_path / "AppIcon.icns"

    assert make_mac_app.make_icon(icns) is True
    assert icns.read_bytes()[:4] == b"icns"
