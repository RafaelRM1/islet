"""Encrypt a secret so that only this user on this computer can read it (Windows' DPAPI).

Elsewhere it is kept as it is, in a file only the user can open.
"""
from . import paths

if paths.WINDOWS:
    import ctypes
    from ctypes import wintypes as w

    class _Blob(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("data", ctypes.c_void_p)]

    _c = ctypes.WinDLL("crypt32", use_last_error=True)
    _k = ctypes.WinDLL("kernel32")
    _k.LocalFree.argtypes = [ctypes.c_void_p]
    for _f in (_c.CryptProtectData, _c.CryptUnprotectData):
        _f.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, w.DWORD, ctypes.POINTER(_Blob)]

    def _run(function, data):
        buf, out = ctypes.create_string_buffer(data, len(data)), _Blob()
        if not function(ctypes.byref(_Blob(len(data), ctypes.addressof(buf))), None, None, None, None, 1, ctypes.byref(out)):  # 1: never show a window
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(out.data, out.size)
        finally:
            _k.LocalFree(out.data)

    def protect(data):
        return _run(_c.CryptProtectData, data)

    def reveal(data):
        return _run(_c.CryptUnprotectData, data)
else:
    def protect(data):
        return data

    def reveal(data):
        return data
