"""
file: systemhotkey.py
description: Windows 全局快捷键注册与组合键转换。
author: IYATT-yx
copyright:  Copyright (c) 2026 IYATT-yx.
            Licensed under the MIT License. See LICENSE file in the project root for full license information.
"""
import ctypes
from ctypes import wintypes
import threading

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

# 修饰键常量
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000  # 防止长按重复触发

ERROR_HOTKEY_ALREADY_REGISTERED = 1409
MODIFIERS = {'Ctrl': MOD_CONTROL, 'Shift': MOD_SHIFT, 'Alt': MOD_ALT}
KEYS = {key: ord(key) for key in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'}
KEYS.update({f'F{number}': 0x6F + number for number in range(1, 25) if number != 12})
KEYS.update({
    'Space': 0x20, 'Enter': 0x0D, 'Tab': 0x09, 'Backspace': 0x08,
    'Insert': 0x2D, 'Delete': 0x2E, 'Home': 0x24, 'End': 0x23,
    'Page Up': 0x21, 'Page Down': 0x22, 'Left': 0x25, 'Up': 0x26,
    'Right': 0x27, 'Down': 0x28,
})
KEY_LABELS = {code: label for label, code in KEYS.items()}
DEFAULT_HOTKEY = (MOD_CONTROL | MOD_SHIFT | MOD_ALT, ord('B'))
LEGACY_HOTKEY = (MOD_CONTROL | MOD_SHIFT | MOD_ALT, ord('A'))


def isValidHotkey(modifiers, key):
    return (
        key in KEY_LABELS
        and not modifiers & ~(MOD_CONTROL | MOD_SHIFT | MOD_ALT)
        and (0x70 <= key <= 0x87 or bool(modifiers & (MOD_CONTROL | MOD_ALT)))
    )


def formatHotkey(hotkey):
    modifiers, key = hotkey
    return '+'.join([name for name, flag in MODIFIERS.items() if modifiers & flag] + [KEY_LABELS[key]])


def eventToHotkey(event):
    modifiers = 0
    if event.state & 0x4:
        modifiers |= MOD_CONTROL
    if event.state & 0x1:
        modifiers |= MOD_SHIFT
    if event.state & 0x20008:
        modifiers |= MOD_ALT
    # Windows Tk exposes the Win32 virtual key as event.keycode.
    return (modifiers, event.keycode) if isValidHotkey(modifiers, event.keycode) else None


class SystemHotkey:
    def __init__(self, onTrigger):
        self.onTrigger = onTrigger
        self.threadId = None
        self.thread = None
        self.hotkeyId = 1
        self.lastError = 0

    def start(self, modifiers: int, vk: int) -> bool:
        ready = threading.Event()

        def msgLoop():
            self.threadId = kernel32.GetCurrentThreadId()
            ok = bool(user32.RegisterHotKey(None, self.hotkeyId, modifiers | MOD_NOREPEAT, vk))
            self.lastError = 0 if ok else ctypes.get_last_error() or 1
            ready.set()
            if not ok:
                self.threadId = None
                return

            msg = wintypes.MSG()
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == WM_HOTKEY and msg.wParam == self.hotkeyId:
                        self.onTrigger()
            finally:
                user32.UnregisterHotKey(None, self.hotkeyId)
                self.threadId = None

        self.thread = threading.Thread(target=msgLoop, daemon=True)
        self.thread.start()
        ready.wait()
        return self.lastError == 0

    def stop(self):
        threadId = self.threadId
        if threadId:
            user32.PostThreadMessageW(threadId, WM_QUIT, 0, 0)
            self.thread.join(timeout=1)
