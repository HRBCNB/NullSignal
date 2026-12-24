"""Dialog for recording the blackout and restore shortcuts."""

import tkinter as tk
from tkinter import ttk

from systemhotkey import DEFAULT_HOTKEY, eventToHotkey, formatHotkey


class HotkeySettingsDialog:
    def __init__(self, root, blackout, restore, onSave, onClose):
        self.onSave = onSave
        self.onClose = onClose
        self.shortcuts = [blackout, restore]
        self.recording = None
        self.window = tk.Toplevel(root)
        self.window.title('自定义快捷键')
        self.window.transient(root)
        self.window.resizable(False, False)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.bind('<KeyPress>', self.onKey)

        panel = ttk.Frame(self.window, padding=14)
        panel.pack(fill=tk.BOTH, expand=True)
        panel.columnconfigure(1, weight=1)
        self.labels = []
        for index, label in enumerate(('挂机黑屏', '恢复内屏')):
            ttk.Label(panel, text=label).grid(row=index, column=0, sticky='w', pady=4)
            value = tk.StringVar(master=self.window)
            self.labels.append(value)
            ttk.Entry(panel, textvariable=value, state='readonly', width=23).grid(
                row=index, column=1, padx=8, sticky='ew'
            )
            ttk.Button(panel, text='录制', command=lambda index=index: self.record(index)).grid(row=index, column=2)

        self.hint = ttk.Label(panel, wraplength=330)
        self.hint.grid(row=2, column=0, columnspan=3, sticky='w', pady=(8, 10))
        ttk.Button(panel, text='恢复默认', command=self.reset).grid(row=3, column=0, sticky='w')
        self.saveButton = ttk.Button(panel, text='保存', command=self.save)
        self.saveButton.grid(row=3, column=2, sticky='e')
        self.refresh()
        self.window.grab_set()
        self.window.focus_set()

    def refresh(self):
        for label, shortcut in zip(self.labels, self.shortcuts):
            label.set(formatHotkey(shortcut))
        self.saveButton.state(['!disabled'])
        self.hint.config(text='设为同一组合键可在黑屏和恢复之间切换。')

    def record(self, index):
        self.recording = index
        self.labels[index].set('请按组合键…')
        self.labels[1 - index].set(formatHotkey(self.shortcuts[1 - index]))
        self.saveButton.state(['disabled'])
        self.hint.config(text='请按带 Ctrl 或 Alt 的组合键，或直接按功能键（F12 除外）。Esc 取消录制。')
        self.window.focus_set()

    def capture(self, shortcut):
        if self.recording is not None:
            self.shortcuts[self.recording] = shortcut
            self.recording = None
            self.refresh()

    def onKey(self, event):
        if event.keysym == 'Escape':
            if self.recording is None:
                self.close()
            else:
                self.recording = None
                self.refresh()
            return 'break'
        if self.recording is not None:
            shortcut = eventToHotkey(event)
            if shortcut is not None:
                self.capture(shortcut)
            return 'break'

    def reset(self):
        self.recording = None
        self.shortcuts[:] = [DEFAULT_HOTKEY, DEFAULT_HOTKEY]
        self.refresh()

    def save(self):
        error = self.onSave(*self.shortcuts)
        if error:
            self.hint.config(text=error)
        else:
            self.close()

    def close(self):
        self.window.destroy()
        self.onClose()
