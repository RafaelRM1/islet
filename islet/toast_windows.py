"""Answer or open a notification the way Windows itself does.

A notification may carry a reply box and the address of its conversation. Windows' official
reader gives neither, so they are looked up in its own (undocumented) notification store. The
answer then goes to the app through the COM object every app registers for exactly that. If any
of this changes, a notification simply has no reply box on the island.
"""
import ctypes
import os
import sqlite3
import uuid
import xml.etree.ElementTree as ET
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import Path

STORE = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Notifications/wpndatabase.db"
CALLBACK = "53E31837-6600-4A81-9395-75CFFE746F94"  # INotificationActivationCallback
LOCAL_SERVER = 4

_ole = ctypes.OleDLL("ole32")
_k = ctypes.WinDLL("kernel32")


@dataclass
class Target:
    app_id: str
    launch: str = None       # opens the conversation
    reply: str = None        # sends what is in the box called `box`
    box: str = None


class _Input(ctypes.Structure):
    _fields_ = [("key", w.LPCWSTR), ("value", w.LPCWSTR)]


def parse(app_id, payload):
    """What can be done with a notification, from its XML."""
    try:
        root = ET.fromstring(payload)
    except (ET.ParseError, ValueError, TypeError):
        return Target(app_id)
    target = Target(app_id, launch=root.get("launch"))
    boxes = {i.get("id") for i in root.iter("input") if i.get("type") == "text"}
    for action in root.iter("action"):
        if action.get("hint-inputId") in boxes and action.get("activationType") == "background":
            target.reply, target.box = action.get("arguments"), action.get("hint-inputId")
            break
    return target


def find(notification, app_id):
    """Only this one notification is read, and only if it belongs to `app_id`."""
    try:
        db = sqlite3.connect(f"{STORE.as_uri()}?mode=ro", uri=True, timeout=1)
        try:
            row = db.execute("SELECT n.Payload FROM Notification n JOIN NotificationHandler h ON h.RecordId = n.HandlerId "
                             "WHERE n.Id = ? AND n.Type = 'toast' AND h.PrimaryId = ?", (notification, app_id)).fetchone()
        finally:
            db.close()
    except (sqlite3.Error, ValueError):
        row = None
    return parse(app_id, row[0]) if row else Target(app_id)


def _activator(app_id):
    """Class id of the object a store app registered for its notifications, or None."""
    family, bang, _ = app_id.partition("!")
    if not bang:
        return None
    count, size = w.UINT(0), w.UINT(0)
    _k.GetPackagesByPackageFamily(family, ctypes.byref(count), None, ctypes.byref(size), None)
    if not count.value:
        return None
    names, text = (w.LPWSTR * count.value)(), ctypes.create_unicode_buffer(size.value)
    if _k.GetPackagesByPackageFamily(family, ctypes.byref(count), names, ctypes.byref(size), text):
        return None
    size, path = w.UINT(1024), ctypes.create_unicode_buffer(1024)
    if _k.GetPackagePathByFullName(names[0], ctypes.byref(size), path):
        return None
    try:
        manifest = ET.parse(Path(path.value) / "AppxManifest.xml")
    except (OSError, ET.ParseError):
        return None
    return next((e.get("ToastActivatorCLSID") for e in manifest.iter() if e.get("ToastActivatorCLSID")), None)


def _guid(text):
    return (ctypes.c_char * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def _activate(app_id, arguments, inputs):
    clsid = _activator(app_id)
    if not clsid:
        raise OSError("no activator")
    try:
        _ole.CoInitializeEx(None, 0)
        ours = True
    except OSError:  # this thread already has another kind of apartment, which works too
        ours = False
    try:
        obj = ctypes.c_void_p()
        _ole.CoCreateInstance(_guid(clsid), None, LOCAL_SERVER, _guid(CALLBACK), ctypes.byref(obj))
        table = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        try:
            try:
                _ole.CoAllowSetForegroundWindow(obj, None)  # let it come to the front
            except OSError:
                pass
            data = (_Input * max(1, len(inputs)))(*[_Input(k, v) for k, v in inputs.items()])
            call = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, w.LPCWSTR, w.LPCWSTR, ctypes.POINTER(_Input), w.ULONG)(table[3])
            call(obj, app_id, arguments, data, len(inputs))
        finally:
            ctypes.WINFUNCTYPE(w.ULONG, ctypes.c_void_p)(table[2])(obj)
    finally:
        if ours:
            _ole.CoUninitialize()


def send_reply(target, text):
    _activate(target.app_id, target.reply, {target.box: text})


def open_app(target):
    """Open the conversation if the notification says which, or else the app."""
    if target.launch:
        try:
            return _activate(target.app_id, target.launch, {})
        except OSError:
            pass
    os.startfile(rf"shell:AppsFolder\{target.app_id}")
