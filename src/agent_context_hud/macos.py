"""Optional macOS polish through the Objective-C runtime (ctypes, no extra packages): keep the HUD on
every Space and above full-screen apps, float above normal windows, and hide the Dock icon."""

from __future__ import annotations

import ctypes
import ctypes.util

_CAN_JOIN_ALL_SPACES = 1 << 0
_STATIONARY = 1 << 4
_IGNORES_CYCLE = 1 << 6
_FULLSCREEN_AUXILIARY = 1 << 8
_FLOATING_LEVEL = 3
_ACCESSORY_POLICY = 1


def visible_frame() -> "tuple | None":
    """Main screen's usable area (minus menu bar and Dock) as (left, top, right, bottom) in
    top-left-origin coordinates, the way Tk positions windows."""
    try:
        import platform

        class CGPoint(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

        class CGSize(ctypes.Structure):
            _fields_ = [("w", ctypes.c_double), ("h", ctypes.c_double)]

        class CGRect(ctypes.Structure):
            _fields_ = [("origin", CGPoint), ("size", CGSize)]

        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        get_obj = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(send)
        screen = get_obj(objc.objc_getClass(b"NSScreen"), objc.sel_registerName(b"mainScreen"))
        if not screen:
            return None
        if platform.machine() == "arm64":
            get_rect = ctypes.CFUNCTYPE(CGRect, ctypes.c_void_p, ctypes.c_void_p)(send)
            full = get_rect(screen, objc.sel_registerName(b"frame"))
            vis = get_rect(screen, objc.sel_registerName(b"visibleFrame"))
        else:  # x86_64 returns large structs through objc_msgSend_stret
            stret = ctypes.cast(objc.objc_msgSend_stret, ctypes.c_void_p).value
            fn = ctypes.CFUNCTYPE(None, ctypes.POINTER(CGRect), ctypes.c_void_p, ctypes.c_void_p)(stret)
            full, vis = CGRect(), CGRect()
            fn(ctypes.byref(full), screen, objc.sel_registerName(b"frame"))
            fn(ctypes.byref(vis), screen, objc.sel_registerName(b"visibleFrame"))
        top = full.size.h - (vis.origin.y + vis.size.h)
        return (vis.origin.x, top, vis.origin.x + vis.size.w, top + vis.size.h)
    except Exception:
        return None


def make_floating(hide_dock_icon: bool = True) -> bool:
    try:
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send_addr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value

        def msg(restype, *argtypes):
            return ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(send_addr)

        def sel(name: bytes) -> int:
            return objc.sel_registerName(name)

        app = msg(ctypes.c_void_p)(objc.objc_getClass(b"NSApplication"), sel(b"sharedApplication"))
        if not app:
            return False
        if hide_dock_icon:
            msg(ctypes.c_bool, ctypes.c_long)(app, sel(b"setActivationPolicy:"), _ACCESSORY_POLICY)
        windows = msg(ctypes.c_void_p)(app, sel(b"windows"))
        count = msg(ctypes.c_ulong)(windows, sel(b"count"))
        for i in range(count):
            w = msg(ctypes.c_void_p, ctypes.c_ulong)(windows, sel(b"objectAtIndex:"), i)
            msg(None, ctypes.c_ulong)(w, sel(b"setCollectionBehavior:"),
                                      _CAN_JOIN_ALL_SPACES | _STATIONARY | _IGNORES_CYCLE | _FULLSCREEN_AUXILIARY)
            msg(None, ctypes.c_long)(w, sel(b"setLevel:"), _FLOATING_LEVEL)
            msg(None, ctypes.c_bool)(w, sel(b"setHidesOnDeactivate:"), False)
        return True
    except Exception:
        return False
