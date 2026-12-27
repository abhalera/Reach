# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_data_files
from pathlib import Path
import importlib.metadata as meta

assets = [('hand_landmarker.task','.'), ('reach.ico','.'), ('WINDOWS.md','.')]
for dist in meta.distributions():
    name = dist.metadata["Name"]
    for file in dist.files or []:
        if file.name.lower().startswith(('license','copying','notice')) and file.suffix not in ('.py','.pyc'):
            src = dist.locate_file(file)
            if src.is_file():
                assets.append((str(src), 'licenses/' + name + '/' + str(file.parent).replace('..','_')))
a = Analysis(['desktop.py'], pathex=[], binaries=collect_dynamic_libs("mediapipe") + collect_dynamic_libs("uiautomation"),
             datas=assets, hiddenimports=['mediapipe.tasks.c','comtypes.gen.UIAutomationClient','comtypes.gen.stdole'],
             hooksconfig={'matplotlib':{'backends':['Agg']}},
             excludes=['tkinter','PySide6.QtWebEngineCore','PySide6.QtQml','PySide6.QtQuick','IPython'])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Reach", console=False,
          icon="reach.ico", upx=False, version="version.txt")
coll = COLLECT(exe,a.binaries,a.datas, name='Reach', upx=False)
