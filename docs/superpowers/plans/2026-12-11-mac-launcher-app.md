# macOS 실행 앱 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Dock·Launchpad·Spotlight에서 한 번 눌러 Director를 켜고 콘솔을 여는 `AI DEV DIRECTOR.app`을 만들어 주는 스크립트.

**Architecture:** `scripts/make_mac_app.py`가 앱 번들(Info.plist, `Contents/MacOS/launcher` zsh 스크립트, 아이콘)을 생성한다. launcher는 만들 때 박아 둔 저장소 경로에서 기존 `scripts/mac_companion.py start`를 실행하고, 실패하면 `osascript`(PATH로 찾음) 알림 창을 띄운다.

**Tech Stack:** Python 3.12 표준 라이브러리(plistlib, shlex, subprocess), zsh, macOS 기본 도구(osascript JXA, sips, iconutil), pytest.

**Spec:** `docs/superpowers/specs/2026-12-11-mac-launcher-app-design.md`

## Global Constraints

- 앱 이름 `AI DEV DIRECTOR`, 번들 `AI DEV DIRECTOR.app`, 실행 파일 `Contents/MacOS/launcher`, 식별자 `local.aidev.director`.
- 설치 위치: `/Applications`(쓰기 가능할 때), 아니면 `~/Applications`. 다시 만들면 기존 앱을 통째로 교체.
- 추가 패키지 설치 없음. 서명·공증·로그인 자동 실행·메뉴 막대 없음.
- 서버 실행·브라우저 열기 로직은 `scripts/mac_companion.py`를 그대로 호출(복제 금지).
- 테스트는 실제 서버를 켜지 않는다(가짜 저장소의 가짜 python·osascript 사용). 실제 알림 창을 띄우지 않는다.
- 커밋은 사용자가 요청할 때만.

## Review Focus

- 저장소 경로에 공백·작은따옴표가 있음 → launcher가 그대로 동작 (Task 1 테스트 경로에 `my dir's repo` 사용).
- 앱을 만든 뒤 저장소를 옮기거나 지움 → 조용히 끝나지 않고 "저장소를 찾을 수 없습니다" 알림.
- 서버 실행 실패(포트 점유 등) → `mac_companion.py`의 마지막 오류 줄을 담은 알림.
- 이미 있는 앱 위에 다시 만들기 → 옛 파일이 남지 않음.
- `/Applications`에 쓸 수 없음 → `~/Applications`에 만듦.

---

### Task 1: 앱 번들 생성기와 launcher

**Files:**
- Create: `scripts/make_mac_app.py`
- Test: `tests/test_mac_app.py`

**Interfaces:**
- Produces: `APP_NAME = "AI DEV DIRECTOR"`; `build_app(repo: Path, dest_dir: Path, icon: bool = True) -> Path` (번들 경로 반환, 기존 번들 교체);
  `default_destination() -> Path`; `make_icon(icns_path: Path) -> bool`(실패 시 False, 앱은 아이콘 없이 동작); `main(argv: list[str] | None = None) -> int` (`--dest DIR` 선택).

- [ ] **Step 1: 실패하는 테스트 작성** — 공통 픽스처: `tmp_path / "my dir's repo"`에 `.venv/bin/python`(호출 시 `$PWD`와 인자를 기록하는 zsh 스텁, 실행 권한)과 `scripts/mac_companion.py`(빈 파일); `stubs/osascript`(인자를 기록하는 스텁). launcher는 `env={"HOME": ..., "PATH": f"{stubs}:/usr/bin:/bin"}`로 실행.
  - `test_built_app_starts_the_director_from_its_repo`: Info.plist의 `CFBundleExecutable == "launcher"`, `CFBundlePackageType == "APPL"`, `CFBundleName == "AI DEV DIRECTOR"`, `CFBundleIdentifier == "local.aidev.director"`; launcher 실행 권한; 실행 결과 종료 코드 0, 기록된 cwd == 저장소 경로, 인자 == `scripts/mac_companion.py start`, osascript 호출 없음.
  - `test_app_alerts_when_its_repo_is_gone`: 저장소 삭제 후 실행 → 종료 코드 ≠ 0, osascript 기록에 `저장소를 찾을 수 없습니다`와 저장소 경로.
  - `test_app_alerts_with_the_reason_when_start_fails`: 스텁 python이 `RuntimeError: 서버 실행 실패: data/companion.err 파일을 확인하세요.`를 마지막 줄로 출력하고 1로 종료 → 알림에 그 문장.
  - `test_rebuilding_replaces_the_old_app`: 두 번째 빌드 후 첫 번들에 넣어 둔 `stale.txt`가 없음.
  - `test_default_destination_falls_back_to_home_applications`: `os.access`가 False면 `Path.home() / "Applications"`(생성됨).
  - `test_icon_is_a_real_icns` (darwin 전용): `make_icon(tmp/"AppIcon.icns")`가 True, 파일이 `b"icns"`로 시작.
- [ ] **Step 2: 실행해 실패 확인** — `.venv/bin/python -m pytest -q tests/test_mac_app.py` → ModuleNotFoundError/ImportError.
- [ ] **Step 3: 구현** — launcher는 저장소 경로를 `shlex.quote`로 박는다. 알림은 메시지를 argv로 넘겨(`osascript -e 'on run argv' -e 'display alert "AI DEV DIRECTOR" message (item 1 of argv) as critical' -e 'end run' "$msg"`) 따옴표 문제를 피한다. 실패 시 출력의 마지막 줄을 알림에 담는다. 아이콘: JXA(AppKit)로 1024px PNG를 그리고 `sips`로 iconset 크기들을 만든 뒤 `iconutil -c icns`.
- [ ] **Step 4: 통과 확인** — 같은 명령 → 6 passed.

### Task 2: 더블클릭 래퍼, README, 실제 확인

**Files:**
- Create: `make-app.command` (`start.command`와 같은 형태: `exec .venv/bin/python scripts/make_mac_app.py "$@"`, 실행 권한)
- Modify: `README.md` "빠른 시작"의 윈도우 콘솔 켜기 아래에 macOS 항목(앱 만들기·실행·끄기·저장소 이동 시 다시 만들기).

- [ ] **Step 1:** `zsh make-app.command`로 실제 앱 생성 → `/Applications/AI DEV DIRECTOR.app` 출력.
- [ ] **Step 2:** 서버가 켜진 상태에서 `open -a "/Applications/AI DEV DIRECTOR.app"` → 서버 pid 그대로, 콘솔 탭이 열림.
- [ ] **Step 3:** 진행 중 미션이 없음을 확인하고 `stop.command`로 끈 뒤 앱으로 열기 → 새 pid가 8081에서 응답(`/ops/state` 200), 환경에 `CLAUDECODE`·`CLAUDE_CODE_*`·`ANTHROPIC_BASE_URL` 없음.
- [ ] **Step 4:** 전체 테스트에서 새 실패 없음(기존 10개 실패 목록과 비교).
