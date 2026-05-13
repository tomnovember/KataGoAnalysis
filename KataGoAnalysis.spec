# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置。

用法：
    pip install pyinstaller
    pyinstaller KataGoAnalysis.spec

产物：
    dist/KataGoAnalysis/KataGoAnalysis.exe   主入口（双击启动）
    dist/KataGoAnalysis/_internal/...        所有依赖（dll / pyd / Python 标准库等）
    dist/KataGoAnalysis/_internal/foxgo/resources/ocr_templates/*.png   OCR 模板

发布：把整个 dist/KataGoAnalysis/ 目录打包成 zip 上传到 GitHub Releases。
用户解压后双击 KataGoAnalysis.exe 即可。

模式：onedir（启动快，比 onefile 解压 5-10 秒等待要好得多）+ windowed（无 console 黑窗）
"""

block_cipher = None


a = Analysis(
    ['foxgo/app/main.py'],
    pathex=[],
    binaries=[],
    datas=[
        # OCR 模板：打包到 foxgo/resources/ocr_templates/，paths.py 通过 sys._MEIPASS 找
        ('foxgo/resources/ocr_templates', 'foxgo/resources/ocr_templates'),
    ],
    hiddenimports=[
        # PyQt6 + numpy + cv2 + psutil 各自的 hook 由 PyInstaller 自带，
        # 这里留空。若打包后报 ModuleNotFoundError 再加。
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 不需要的大模块，能砍一些就砍一些
        'tkinter',
        'matplotlib',
        'PIL',
        'IPython',
        'pytest',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='KataGoAnalysis',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                  # UPX 可能跟 PyQt6 的某些 dll 不兼容，关掉更稳
    console=False,              # ★ windowed 模式，双击不弹黑色 console 窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    # icon='foxgo/resources/icon.ico',   # TODO: 有图标后取消注释
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='KataGoAnalysis',
)
