# Run through build.ps1. Makes one folder with two programs that share everything:
# islet.exe for the terminal, and isletw.exe, which opens no console window, for the menu.
import importlib.util
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.win32.versioninfo import FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo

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
version = re.search(r'__version__ = "(.+)"', (root / "islet/__init__.py").read_text(encoding="utf-8"))[1]
numbers = (*map(int, version.split(".")), 0)


def about(name):
    """What Windows shows under Properties, Details."""
    text = {"CompanyName": "Islet", "FileDescription": "Islet", "FileVersion": version, "InternalName": name, "LegalCopyright": "MIT License, RafaelRM1",
            "OriginalFilename": f"{name}.exe", "ProductName": "Islet", "ProductVersion": version}
    return VSVersionInfo(FixedFileInfo(filevers=numbers, prodvers=numbers), [
        StringFileInfo([StringTable("040904B0", [StringStruct(k, v) for k, v in text.items()])]), VarFileInfo([VarStruct("Translation", [1033, 1200])])])


programs = [EXE(pyz, a.scripts, exclude_binaries=True, name=name, console=console, icon=icon, version=about(name), upx=False)
            for name, console in (("islet", True), ("isletw", False))]
COLLECT(*programs, a.binaries, a.datas, name="Islet", upx=False)
