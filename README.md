<div align="center">

# Reach

### A camera-guided pointer controlled from your keyboard

Move, click, drag, and scroll with a webcam and a comfortable reach zone.

[Download for Windows](https://github.com/abhalera/Reach/releases/latest) ·
[Setup guide](WINDOWS.md) ·
[Demo video](https://github.com/abhalera/Reach/releases/latest)

</div>

![Reach desktop app showing live fingertip tracking over a keyboard](Reach-preview.png)

![Silent Reach demo](assets/Reach-demo.gif)

## What it does

Reach maps a tracked fingertip on your keyboard to the screen. A marked fingernail can use the **Nail dot** tracker, and **Finger landmark** is available when you prefer not to use a marker. Calibration maps four comfortable points to your display.

- Left and right click, click-and-drag, middle click, and vertical or horizontal scrolling
- Scroll speed, direction, momentum, and five key bindings can be changed in **Controls**
- Fine aiming with **Left Shift**
- System tray controls and a global emergency stop
- Camera processing runs locally

## Install

1. Download **Reach-Setup.exe** from [the latest release](https://github.com/abhalera/Reach/releases/latest).
2. Run the installer and open **Reach** from the Start menu.
3. Choose **Import setup** if you have an existing Reach configuration. Otherwise, start the camera and choose **Calibrate reach**.
4. Enable mouse mode with **F3** when calibration is ready.

The camera starts off. Reach stores settings and its error log under %LOCALAPPDATA%\ReachMouse. The current installer is unsigned, so Windows SmartScreen may show a warning. The release includes a SHA-256 checksum for download verification.

## Default controls

| Key | Action |
| --- | --- |
| **F3** | Enable or disable mouse mode |
| **F9** | Emergency stop and release held buttons |
| **F** | Left click or drag |
| **D** | Right click |
| **S** | Tap for middle click, hold while moving to scroll |
| **Ctrl + S** | Zoom with vertical scrolling in supported apps |
| **A / Q** | Browser back / forward |
| **Left Shift** | Fine aiming |

Typing returns Reach to keyboard mode. Key bindings and scrolling options are configurable while the camera is off. See the [Windows guide](WINDOWS.md) for calibration, camera setup, tray behavior, and scroll details.

## Build from source

Builds target Windows x64 with Python 3.12.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\download_model.ps1
.\.venv\Scripts\python.exe -m unittest test_desktop test_mouse test_scroll_motion
.\build.ps1 -AppOnly
~~~

The model is downloaded from Google's MediaPipe model storage and is kept out of Git history. The app-only build is written to dist\Reach. To build the installer too, install NSIS 3 or pass the path to makensis.exe with -Compiler. Build details are in [WINDOWS.md](WINDOWS.md).

## Privacy and licensing

Camera frames are processed on the device and are not uploaded by Reach. The installer includes third-party license notices for its bundled runtime dependencies.

This repository is public for inspection. A license for reusing Reach source code has not been selected.

The hand-landmarker model is a MediaPipe asset. See the [MediaPipe Hand Landmarker documentation](https://developers.google.com/edge/mediapipe/solutions/vision/hand_landmarker) and [MediaPipe license](https://github.com/google-ai-edge/mediapipe/blob/master/LICENSE).
