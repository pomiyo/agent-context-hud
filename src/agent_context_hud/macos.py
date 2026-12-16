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


def shape_window(radius: float, border_alpha: float = 0.10) -> bool:
    """Round our borderless windows: clear, non-opaque window + a layer-backed content view with a
    corner radius, clipping and a hairline border. The system shadow then follows the rounded shape.
    (Tk 9's `systemTransparent` draws black, so canvas transparency can't be used for this.)"""
    try:
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send_addr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value

        def msg(restype, *argtypes):
            return ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(send_addr)

        sel = objc.sel_registerName
        ns_color = objc.objc_getClass(b"NSColor")
        clear = msg(ctypes.c_void_p)(ns_color, sel(b"clearColor"))
        edge = msg(ctypes.c_void_p, ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double)(
            ns_color, sel(b"colorWithSRGBRed:green:blue:alpha:"), 1.0, 1.0, 1.0, border_alpha)
        edge_cg = msg(ctypes.c_void_p)(edge, sel(b"CGColor"))
        app = msg(ctypes.c_void_p)(objc.objc_getClass(b"NSApplication"), sel(b"sharedApplication"))
        windows = msg(ctypes.c_void_p)(app, sel(b"windows"))
        for i in range(msg(ctypes.c_ulong)(windows, sel(b"count"))):
            w = msg(ctypes.c_void_p, ctypes.c_ulong)(windows, sel(b"objectAtIndex:"), i)
            msg(None, ctypes.c_bool)(w, sel(b"setOpaque:"), False)
            msg(None, ctypes.c_void_p)(w, sel(b"setBackgroundColor:"), clear)
            msg(None, ctypes.c_bool)(w, sel(b"setHasShadow:"), True)
            view = msg(ctypes.c_void_p)(w, sel(b"contentView"))
            if not view:
                continue
            msg(None, ctypes.c_bool)(view, sel(b"setWantsLayer:"), True)
            layer = msg(ctypes.c_void_p)(view, sel(b"layer"))
            if not layer:
                continue
            msg(None, ctypes.c_double)(layer, sel(b"setCornerRadius:"), float(radius))
            msg(None, ctypes.c_bool)(layer, sel(b"setMasksToBounds:"), True)
            msg(None, ctypes.c_double)(layer, sel(b"setBorderWidth:"), 1.0)
            msg(None, ctypes.c_void_p)(layer, sel(b"setBorderColor:"), edge_cg)
            msg(None)(w, sel(b"invalidateShadow"))
        return True
    except Exception:
        return False


def refresh_shadow() -> bool:
    """Give our windows the system drop shadow and recompute it from the current (rounded) shape."""
    try:
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send_addr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value

        def msg(restype, *argtypes):
            return ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(send_addr)

        sel = objc.sel_registerName
        app = msg(ctypes.c_void_p)(objc.objc_getClass(b"NSApplication"), sel(b"sharedApplication"))
        windows = msg(ctypes.c_void_p)(app, sel(b"windows"))
        for i in range(msg(ctypes.c_ulong)(windows, sel(b"count"))):
            w = msg(ctypes.c_void_p, ctypes.c_ulong)(windows, sel(b"objectAtIndex:"), i)
            msg(None, ctypes.c_bool)(w, sel(b"setHasShadow:"), True)
            msg(None)(w, sel(b"invalidateShadow"))
        return True
    except Exception:
        return False


def activate_app() -> bool:
    """Bring this (Dock-less, accessory) app to the front so a dialog's text field gets the keyboard."""
    try:
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send_addr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value

        def msg(restype, *argtypes):
            return ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(send_addr)

        app = msg(ctypes.c_void_p)(objc.objc_getClass(b"NSApplication"), objc.sel_registerName(b"sharedApplication"))
        if not app:
            return False
        msg(None, ctypes.c_bool)(app, objc.sel_registerName(b"activateIgnoringOtherApps:"), True)
        return True
    except Exception:
        return False


def make_floating(hide_dock_icon: bool = True, transparent: bool = False) -> bool:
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
        clear = msg(ctypes.c_void_p)(objc.objc_getClass(b"NSColor"), sel(b"clearColor"))
        for i in range(count):
            w = msg(ctypes.c_void_p, ctypes.c_ulong)(windows, sel(b"objectAtIndex:"), i)
            msg(None, ctypes.c_ulong)(w, sel(b"setCollectionBehavior:"),
                                      _CAN_JOIN_ALL_SPACES | _STATIONARY | _IGNORES_CYCLE | _FULLSCREEN_AUXILIARY)
            msg(None, ctypes.c_long)(w, sel(b"setLevel:"), _FLOATING_LEVEL)
            msg(None, ctypes.c_bool)(w, sel(b"setHidesOnDeactivate:"), False)
            if transparent:  # let the rounded corners show the desktop instead of black
                msg(None, ctypes.c_bool)(w, sel(b"setOpaque:"), False)
                msg(None, ctypes.c_void_p)(w, sel(b"setBackgroundColor:"), clear)
        return True
    except Exception:
        return False
