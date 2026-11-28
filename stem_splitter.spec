# PyInstaller spec for the Stem Splitter desktop app.
# Build with: pyinstaller stem_splitter.spec
from PyInstaller.utils.hooks import collect_all

datas = [
    ("stem_splitter/templates", "templates"),
    ("stem_splitter/static", "static"),
]
binaries = []
hiddenimports = [
    "torio", "torio.lib", "torio.io",
    # pywebview en Windows elige su backend en tiempo de ejecucion probando
    # estos imports uno a uno (ver webview/platforms/__init__.py): sin
    # listarlos aqui, PyInstaller no los detecta (son opcionales a nivel de
    # codigo) y la ventana falla al crearse en el .exe aunque funcione en
    # local sin empaquetar.
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "webview.platforms.mshtml",
    "clr_loader",
]

for pkg in ("torch", "torchaudio", "demucs", "einops", "julius", "openunmix", "imageio_ffmpeg", "diffq", "lameenc", "webview", "clr_loader"):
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
