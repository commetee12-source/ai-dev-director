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


def main():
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
        env = os.environ.copy()
        env["PATH"] = os.pathsep.join([str(ROOT / ".venv/bin"), str(Path.home() / ".local/bin"),
                                     "/opt/homebrew/bin", "/usr/local/bin", env.get("PATH", "")])
        with (ROOT / "data/companion.log").open("ab") as out, (ROOT / "data/companion.err").open("ab") as err:
            process = subprocess.Popen([sys.executable, "-u", str(ROOT / "companion_server.py")],
                                       cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                       stdout=out, stderr=err, start_new_session=True)
        for _ in range(60):
            if state():
                break
            if process.poll() is not None:
                raise RuntimeError("서버 실행 실패: data/companion.err 파일을 확인하세요.")
            time.sleep(0.5)
        else:
            raise RuntimeError("서버 응답 대기 시간 초과: data/companion.err 파일을 확인하세요.")
    print("AI DEV DIRECTOR: " + URL)
    if "--no-browser" not in sys.argv:
        subprocess.run(["open", URL], check=True)


if __name__ == "__main__":
    main()
