# PyInstaller spec for the Stem Splitter desktop app.
# Build with: pyinstaller stem_splitter.spec
# Runs on whichever OS invokes PyInstaller - there is no cross-compiling a
# Windows .exe from macOS or vice versa, so Windows builds happen on a
# windows-latest CI runner and macOS builds on a macos-latest runner.
import sys

from PyInstaller.utils.hooks import collect_all

datas = [
    ("stem_splitter/templates", "templates"),
    ("stem_splitter/static", "static"),
]
binaries = []
hiddenimports = ["torio", "torio.lib", "torio.io"]

# pywebview picks its backend at runtime by probing these imports one by one
# (see webview/platforms/__init__.py): since that's optional at the code
# level, PyInstaller can't detect them by static analysis, and the window
# fails to open in the packaged app even though it works unpackaged. Only
# the current platform's backend module actually exists/installs, so list
# per-OS rather than unconditionally (the other OS's modules simply aren't
# importable here).
if sys.platform == "win32":
    hiddenimports += [
        "webview.platforms.edgechromium",
        "webview.platforms.winforms",
        "webview.platforms.mshtml",
        "clr_loader",
    ]
elif sys.platform == "darwin":
    hiddenimports += ["webview.platforms.cocoa"]
else:
    hiddenimports += ["webview.platforms.gtk", "webview.platforms.qt"]

for pkg in (
    "torch", "torchaudio", "demucs", "einops", "julius", "openunmix", "imageio_ffmpeg",
    "diffq", "lameenc", "webview", "clr_loader",
    # "voz ultra-limpia" (BS-Roformer, via audio-separator) and its own
    # fairly large dependency tree.
    "audio_separator", "librosa", "numba", "llvmlite", "onnxruntime", "onnx",
    "sklearn", "torchvision", "onnx2torch", "ml_collections", "resampy",
    "soundfile", "samplerate", "diffq_fixed",
    # "Mejorar voz" (DeepFilterNet).
    "df", "libdf", "loguru", "appdirs",
):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

a = Analysis(
    ["launcher.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

if sys.platform == "darwin":
    # A raw PyInstaller onefile binary isn't a double-clickable Mac app;
    # wrap it in a proper .app bundle (onedir internally, bundled by BUNDLE)
    # so it behaves like a native desktop app in Finder/Launchpad.
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="StemSplitter",
        console=False,
    )
    coll = COLLECT(exe, a.binaries, a.datas, name="StemSplitter")
    app = BUNDLE(
        coll,
        name="StemSplitter.app",
        bundle_identifier="com.stemsplitter.app",
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="StemSplitter",
        console=False,
        onefile=True,
    )
