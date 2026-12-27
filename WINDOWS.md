# Reach for Windows

Reach is a Windows desktop app that maps a tracked fingertip on your keyboard to the screen. The camera is off until you start it.

The current installer is unsigned, so Windows SmartScreen may show a warning. Verify the downloaded installer against SHA256SUMS.txt attached to the release.

## First run

1. Install Reach with Reach-Setup.exe and launch it from the Start menu.
2. Select a camera, then choose **Start camera**.
3. If you already have a setup, choose **Import setup** and select the folder containing its config.json, reach.json, and reach_dot.json files. Import copies matching settings into Reach and leaves the originals in place.
4. Otherwise, choose **Calibrate reach**. Hold your finger at each of the four suggested corners and tap Space when ready. Press Esc to cancel.
5. Enable mouse mode with F3 after calibration.

Choose **Nail dot** for a dark matte 3–4 mm marker on the pointer fingernail. Choose **Finger landmark** for tracking without a marker. Each tracker saves its own calibration.

## Pointer and safety

F3 toggles mouse mode. Typing switches back to keyboard mode. F9 releases held mouse buttons and latches gesture activation off until you rearm with F3.

The default bindings are editable from **Controls** while the camera is off.

| Key | Action |
| --- | --- |
| F | Left click and drag |
| D | Right click |
| S | Tap for middle click, hold and move to scroll |
| Ctrl + S | Vertical zoom in apps that support Ctrl + wheel |
| A / Q | Back / forward in supported apps |
| Left Shift | Fine aiming |

Scrolling locks to the initial direction of a stroke, vertically or horizontally. Controls lets you change scroll speed, reverse direction, and enable or disable momentum. Release S and hold it again to change scroll axis. In mouse mode, Ctrl + S is reserved for zoom, so switch to keyboard mode before using that shortcut to save.

## Camera, tray, and settings

Camera 0 tries the Logi C270 through FFmpeg when it is available on PATH, then falls back to OpenCV. Other camera indices use OpenCV. Stop the camera before switching devices. Check rotation and mirroring before calibrating a new camera position.

Closing the window hides Reach in the system tray. Click the tray icon to restore it. Right-click the icon for camera, pointer, emergency-stop, and quit actions. **Quit** exits Reach and releases the camera and keyboard hook.

Settings and the error log are stored in %LOCALAPPDATA%\ReachMouse. Uninstall Reach from Windows Installed apps. Uninstalling keeps settings.

## Build

Use Windows x64 and Python 3.12. Install the pinned build dependencies from requirements-build.txt, then run build.ps1. The build downloads the MediaPipe hand-landmarker model from Google's model storage if it is not already present. The app-only build is written to dist\Reach. Creating Reach-Setup.exe also requires NSIS 3. Supply a custom makensis.exe path with the -Compiler parameter if needed.

The installer bundles third-party license notices. PySide6 source is available from [Qt for Python](https://code.qt.io/cgit/pyside/pyside-setup.git/) and Qt source from [qtbase](https://code.qt.io/cgit/qt/qtbase.git/).
