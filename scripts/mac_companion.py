"""Start or gracefully stop the local companion from Finder or Terminal."""
import json
from http.client import HTTPException
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import Request, urlopen
from urllib.error import URLError

ROOT = Path(__file__).resolve().parents[1]
PORT = json.loads((ROOT / "companion.json").read_text())["port"]
URL = f"http://127.0.0.1:{PORT}"


def state():
    try:
        with urlopen(URL + "/ops/state", timeout=3) as response:
            result = json.load(response)
        if "solomon_url" not in result or "csrf" not in result:
            raise RuntimeError(f"Port {PORT} belongs to another application")
        return result
    except (URLError, ConnectionError, TimeoutError, HTTPException):
        return None


def server_env():
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join([str(ROOT / ".venv/bin"), str(Path.home() / ".local/bin"),
                                 "/opt/homebrew/bin", "/usr/local/bin", env.get("PATH", "")])
    return env


def serve():
    """Become the server (no child): the AI DEV DIRECTOR app's hidden server app runs this, and macOS ends whatever
    an app started when that app exits."""
    (ROOT / "data").mkdir(exist_ok=True)
    for fd, name in ((1, "companion.log"), (2, "companion.err")):
        log = os.open(ROOT / "data" / name, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(log, fd)
        os.close(log)
    os.chdir(ROOT)
    os.execve(sys.executable, [sys.executable, "-u", str(ROOT / "companion_server.py")], server_env())


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        serve()
    current = state()
    if len(sys.argv) > 1 and sys.argv[1] == "stop":
        if current:
            request = Request(URL + "/ops/shutdown", method="POST",
                              headers={"X-Solomon-Bridge": current["csrf"]})
            with urlopen(request, timeout=10) as response:
                json.load(response)
            for _ in range(40):
                if state() is None:
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError("서버가 아직 종료 중입니다. 잠시 후 다시 시도하세요.")
        print("AI DEV DIRECTOR 종료 완료")
        return
    if not current:
        (ROOT / "data").mkdir(exist_ok=True)
        if "--server-app" in sys.argv:
            # From the AI DEV DIRECTOR app: a server it started itself would end when it exits, so macOS starts the
            # hidden server app instead (-n: a new one even while an old one is still finishing a system stop).
            subprocess.run(["open", "-n", "-g", "-j", sys.argv[sys.argv.index("--server-app") + 1]], check=True)
            process = None
        else:
            with (ROOT / "data/companion.log").open("ab") as out, (ROOT / "data/companion.err").open("ab") as err:
                process = subprocess.Popen([sys.executable, "-u", str(ROOT / "companion_server.py")],
                                           cwd=ROOT, env=server_env(), stdin=subprocess.DEVNULL,
                                           stdout=out, stderr=err, start_new_session=True)
        for _ in range(60):
            if state():
                break
            if process is not None and process.poll() is not None:
                raise RuntimeError("서버 실행 실패: data/companion.err 파일을 확인하세요.")
            time.sleep(0.5)
        else:
            raise RuntimeError("서버 응답 대기 시간 초과: data/companion.err 파일을 확인하세요.")
    print("AI DEV DIRECTOR: " + URL)
    if "--no-browser" not in sys.argv:
        subprocess.run(["open", URL], check=True)


if __name__ == "__main__":
    main()
