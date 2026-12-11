"""Build AI DEV DIRECTOR.app: one click in the Dock, Launchpad or Spotlight starts the Director and opens its console.

The app runs this repo's `scripts/mac_companion.py start` (when the Director is already running it only opens the
console) and shows a macOS alert instead of failing silently. It holds the repo path it was built from, so run this
again after moving the repo:  ./make-app.command  or  .venv/bin/python scripts/make_mac_app.py [--dest DIR]"""
import argparse
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

APP_NAME = "AI DEV DIRECTOR"
BUNDLE_ID = "local.aidev.director"
SERVER_NAME = f"{APP_NAME} Server"
ROOT = Path(__file__).resolve().parents[1]

# Runs with the environment macOS gives an app (not a terminal's): PATH is /usr/bin:/bin:..., and mac_companion.py
# adds .venv/bin and ~/.local/bin (claude, codex, agy) itself. The alert text goes in as an argument, never as script.
LAUNCHER = """#!/bin/zsh
REPO=@REPO@
alert() {
  osascript -e 'on run argv' -e 'display alert "AI DEV DIRECTOR" message (item 1 of argv) as critical' \\
            -e 'end run' "$1" >/dev/null 2>&1
}
if [[ ! -x "$REPO/.venv/bin/python" || ! -f "$REPO/scripts/mac_companion.py" ]]; then
  alert "저장소를 찾을 수 없습니다: $REPO
director 폴더에서 make-app.command를 다시 실행하세요."
  exit 1
fi
cd "$REPO" || exit 1
SERVER_APP="${0:A:h:h}/Helpers/@SERVER@.app"
if ! out=$("$REPO/.venv/bin/python" scripts/mac_companion.py start --server-app "$SERVER_APP" 2>&1); then
  alert "AI DEV DIRECTOR를 켜지 못했습니다.
${${(f)out}[-1]}"
  exit 1
fi
"""

# macOS ends everything an app started when the app exits, so the launcher's own child would die with it. This hidden
# app (no Dock icon) is started by macOS on its own and its process becomes the server; it ends with a system stop.
SERVER = """#!/bin/zsh
cd @REPO@ || exit 1
exec .venv/bin/python scripts/mac_companion.py serve
"""

# A rounded dark square with "AI" over "DEV", drawn with AppKit at 1024 px (no extra packages).
ICON_JXA = r"""
ObjC.import('AppKit');
function run(argv) {
  const size = 1024;
  const rep = $.NSBitmapImageRep.alloc.initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(
    null, size, size, 8, 4, true, false, $.NSDeviceRGBColorSpace, 0, 0);
  $.NSGraphicsContext.saveGraphicsState;
  $.NSGraphicsContext.setCurrentContext($.NSGraphicsContext.graphicsContextWithBitmapImageRep(rep));
  const rgb = (r, g, b) => $.NSColor.colorWithSRGBRedGreenBlueAlpha(r / 255, g / 255, b / 255, 1);
  const box = $.NSBezierPath.bezierPathWithRoundedRectXRadiusYRadius($.NSMakeRect(100, 100, 824, 824), 185, 185);
  $.NSGradient.alloc.initWithStartingColorEndingColor(rgb(44, 58, 104), rgb(16, 21, 38)).drawInBezierPathAngle(box, -90);
  const text = (s, pt, color, y) => {
    const attrs = $.NSDictionary.dictionaryWithObjectsForKeys(        // keys: NSFontAttributeName, NSForegroundColorAttributeName
      $([$.NSFont.systemFontOfSizeWeight(pt, 0.62), color]), $(['NSFont', 'NSColor']));
    const str = $.NSString.alloc.initWithUTF8String(s);
    str.drawAtPointWithAttributes($.NSMakePoint((size - str.sizeWithAttributes(attrs).width) / 2, y), attrs);
  };
  text('AI', 400, rgb(255, 255, 255), 400);
  text('DEV', 150, rgb(122, 200, 255), 230);
  $.NSGraphicsContext.restoreGraphicsState;
  rep.representationUsingTypeProperties(4, $()).writeToFileAtomically(argv[0], true);
}
"""


def make_icon(icns_path: Path) -> bool:
    """Draw the app icon into `icns_path`. False when any macOS tool fails: the app then works with the default icon."""
    try:
        with tempfile.TemporaryDirectory(prefix="director-icon-") as tmp:
            png, iconset = Path(tmp) / "icon.png", Path(tmp) / "AppIcon.iconset"
            iconset.mkdir()
            subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", ICON_JXA, str(png)],
                           check=True, capture_output=True, timeout=60)
            for size in (16, 32, 128, 256, 512):
                for scale, suffix in ((1, ""), (2, "@2x")):
                    px = str(size * scale)
                    subprocess.run(["/usr/bin/sips", "-z", px, px, str(png), "--out",
                                    str(iconset / f"icon_{size}x{size}{suffix}.png")],
                                   check=True, capture_output=True, timeout=60)
            subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(icns_path)],
                           check=True, capture_output=True, timeout=60)
        return icns_path.is_file()
    except (OSError, subprocess.SubprocessError):
        return False


def build_app(repo: Path, dest_dir: Path, icon: bool = True) -> Path:
    """Write `<dest_dir>/AI DEV DIRECTOR.app` for `repo`, replacing any earlier build. Returns the bundle path."""
    repo = Path(repo).resolve()
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    app = dest_dir / f"{APP_NAME}.app"
    if app.exists():
        shutil.rmtree(app)
    macos, resources = app / "Contents" / "MacOS", app / "Contents" / "Resources"
    macos.mkdir(parents=True)
    resources.mkdir()
    launcher = macos / "launcher"
    launcher.write_text(LAUNCHER.replace("@REPO@", shlex.quote(str(repo))).replace("@SERVER@", SERVER_NAME),
                        encoding="utf-8")
    launcher.chmod(0o755)
    server = app / "Contents" / "Helpers" / f"{SERVER_NAME}.app" / "Contents"
    (server / "MacOS").mkdir(parents=True)
    (server / "MacOS" / "server").write_text(SERVER.replace("@REPO@", shlex.quote(str(repo))), encoding="utf-8")
    (server / "MacOS" / "server").chmod(0o755)
    (server / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": SERVER_NAME, "CFBundleIdentifier": f"{BUNDLE_ID}.server", "CFBundleExecutable": "server",
        "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0", "CFBundleVersion": "1",
        "LSBackgroundOnly": True}))
    info = {"CFBundleName": APP_NAME, "CFBundleDisplayName": APP_NAME, "CFBundleIdentifier": BUNDLE_ID,
            "CFBundleExecutable": "launcher", "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": "1.0", "CFBundleVersion": "1"}
    if icon and make_icon(resources / "AppIcon.icns"):
        info["CFBundleIconFile"] = "AppIcon"
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info))
    os.utime(app)                                   # let Finder and Launchpad notice the new bundle
    return app


def default_destination() -> Path:
    """/Applications when this user can write there, else ~/Applications (Launchpad and Spotlight show both)."""
    system = Path("/Applications")
    if system.is_dir() and os.access(system, os.W_OK):
        return system
    home = Path.home() / "Applications"
    home.mkdir(exist_ok=True)
    return home


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME}.app 만들기")
    parser.add_argument("--dest", type=Path, help="앱을 만들 폴더 (기본: /Applications, 쓸 수 없으면 ~/Applications)")
    args = parser.parse_args(argv)
    app = build_app(ROOT, args.dest or default_destination())
    print(f"만들었습니다: {app}")
    print("Launchpad나 Spotlight에서 'AI DEV DIRECTOR'를 열거나, Dock에 끌어다 두세요.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
