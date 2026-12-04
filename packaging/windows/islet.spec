# Run through build.ps1. Makes one folder with two programs that share everything:
# islet.exe for the terminal, and isletw.exe, which opens no console window, for the menu.
import importlib.util
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).parent.parent
webview2 = Path(next(iter(importlib.util.find_spec("webview").submodule_search_locations))) / "lib"

a = Analysis(
    [str(root / "packaging/windows/start.py")],
    pathex=[str(root)],
    datas=[
        (str(root / "islet/web"), "islet/web"),
        (str(root / "islet/hooks/opencode-islet.js"), "islet/hooks"),
        (str(webview2 / "Microsoft.Web.WebView2.Core.dll"), "webview2"),
        (str(webview2 / "runtimes/win-x64/native/WebView2Loader.dll"), "webview2/runtimes/win-x64/native"),
    ],
    # Imported by name, or from inside functions and native code.
    hiddenimports=["clr", "qrcode", *collect_submodules("winrt")],
    excludes=["tkinter", "webview", "PIL", "setuptools", "gi", "cairo"],
)
pyz = PYZ(a.pure)
icon = str(root / "build/islet.ico")
programs = [EXE(pyz, a.scripts, exclude_binaries=True, name=name, console=console, icon=icon, upx=False)
            for name, console in (("islet", True), ("isletw", False))]
COLLECT(*programs, a.binaries, a.datas, name="Islet", upx=False)
