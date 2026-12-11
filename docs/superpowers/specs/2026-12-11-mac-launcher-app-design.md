# macOS 실행 앱 (AI DEV DIRECTOR.app) — 짧은 설계

## 의도
지금은 Finder에서 director 폴더를 찾아 `start.command`를 더블클릭해야 하고, 그때마다 터미널 창이 뜬다.
Dock·Launchpad·Spotlight에서 아이콘 한 번으로 Director를 켜고 콘솔을 열 수 있게 한다.

## 목표 / 비목표
- 목표: 아이콘 클릭 → 서버가 꺼져 있으면 켜고 콘솔(http://127.0.0.1:8081)을 연다. 켜져 있으면 콘솔만 연다. 터미널 창은 뜨지 않는다.
- 목표: 실행에 실패하면 조용히 끝나지 않고 macOS 알림 창으로 이유(`data/companion.err` 확인 안내)를 보여 준다.
- 비목표: 메뉴 막대 상태 표시, 로그인 시 자동 실행, 코드 서명·공증, 다른 맥으로 배포.
- 끄기는 기존 콘솔의 "시스템 중지" 버튼(또는 `stop.command`)을 그대로 쓴다.

## 접근 방식
- 고른 것: **실행 전용 앱.** 기존 `scripts/mac_companion.py start`를 호출하는 작은 앱 번들.
- 고르지 않은 것: 메뉴 막대 앱. 상태는 보이지만 늘 떠 있는 프로세스와 추가 라이브러리(또는 Swift)가 필요하고, 끄기는 이미 콘솔에 있다.

## 만드는 방식 (Claude의 판단, 고칠 수 있음)
- 저장소에 앱을 만들어 주는 스크립트를 둔다: `scripts/make_mac_app.py` (+ 더블클릭용 `make-app.command`).
  - 실행하면 `AI DEV DIRECTOR.app`을 `/Applications`에 만든다(쓸 수 없으면 `~/Applications`). 다시 실행하면 덮어쓴다.
  - 앱 안의 실행 파일은 짧은 셸 스크립트로, 만들 때의 저장소 경로를 담아 `<저장소>/.venv/bin/python scripts/mac_companion.py start`를 실행한다.
  - (2026-12-11 수정) macOS는 앱이 끝나면 그 앱이 띄운 프로세스를 새 세션이어도 모두 정리한다. 실제로 앱으로 켠 서버가 1초 만에 꺼졌다.
    그래서 앱 안에 숨은 보조 앱 `Contents/Helpers/AI DEV DIRECTOR Server.app`(LSBackgroundOnly)을 두고,
    `mac_companion.py start --server-app <보조 앱>`이 `open -n -g -j`로 macOS에 그 앱을 따로 띄우게 한다.
    보조 앱의 프로세스는 `mac_companion.py serve`로 서버 자신이 되어(exec) 시스템 중지 때 끝난다.
    저장소를 옮기면 스크립트를 다시 실행하면 된다(그 전에 앱을 열면 "저장소를 찾을 수 없음" 알림).
  - 실패하면 `osascript`로 알림 창을 띄운다.
  - 아이콘은 추가 설치 없이 macOS 기본 도구로 간단한 아이콘을 그려 넣는다.
- 환경: Dock에서 연 앱은 이 대화 세션 같은 다른 프로그램의 환경 변수를 물려받지 않는다. AI CLI 경로(`~/.local/bin`)는 `mac_companion.py`가 이미 PATH에 넣는다.
- README에 맥 빠른 시작(앱 만들기·실행·끄기)을 추가한다.

## 확인 방법
- 자동 테스트: 만든 앱 번들의 구조(Info.plist, 실행 권한, 저장소 경로·명령)가 맞는지, 저장소가 없을 때 알림 경로를 타는지.
- 실제 확인: 앱을 만들어 `open`으로 연다. ① 서버가 켜진 상태에서 콘솔만 열리는지, ② 진행 중인 미션이 없을 때 Director를 한 번 끄고 앱으로 켜지는지,
  새 서버 환경에 Claude 세션 변수가 없는지 확인한다.
