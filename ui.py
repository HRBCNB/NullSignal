"""
file: ui.py
description: GUI 主界面 & 交互逻辑
author: IYATT-yx
copyright:  Copyright (c) 2026 IYATT-yx.
            Licensed under the MIT License. See LICENSE file in the project root for full license information.
"""
import os
from queue import Empty, SimpleQueue
import threading
import tkinter as tk
from tkinter import ttk
from tkinter import messagebox
import pystray

from systemhotkey import DEFAULT_HOTKEY, LEGACY_HOTKEY, SystemHotkey, formatHotkey
from hotkeysettings import HotkeySettingsDialog
from buildtime import buildTime
from config import (
    getIconPath, getAutoBlackoutOnLogon, setAutoBlackoutOnLogon,
    getBlackoutHotkeys, setBlackoutHotkeys,
)
from win32utils import executeBlackoutSequence
from powerchecker import fetchPowerRequests
from systemtray import SystemTray

from pystartup import StartupManager

class NullSignalApp:
    def __init__(self, root, hidewindow: bool=False):
        self.root = root
        self.name = 'NullSignal'
        self.fullName = 'NullSignal 息屏工具'
        self.root.title(f'{self.fullName} by IYATT-yx {buildTime}')
        self.root.geometry('560x460')
        self.root.resizable(True, True)

        # 初始化自启动设置
        StartupManager.init(projectName=self.name, args=['--hide'], mode=StartupManager.MODE_TASK_SCHEDULER)

        # 点击关闭隐藏窗口
        self.root.protocol("WM_DELETE_WINDOW", lambda: self.root.withdraw())

        self.iconPath = getIconPath()
        self.setupWindowIcon()

        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        self.isRunningBlackout = False
        self.blackoutStopEvent = None
        self.isQuitting = False
        self.hotkeyEvents = SimpleQueue()
        self.hotkeyPoll = None
        self.registeredHotkeys = {}
        self.hotkeyDialog = None
        try:
            self.blackoutHotkey, self.restoreHotkey = getBlackoutHotkeys()
        except OSError as error:
            self.blackoutHotkey = self.restoreHotkey = DEFAULT_HOTKEY
            messagebox.showerror('快捷键设置', f'读取快捷键失败：{error}', parent=self.root)

        # 主界面
        self.initUi()
        # 托盘
        self.systemTray = None
        self.initSystemTray()
        self.systemTray.start()
        
        self.refreshBlockerStatus()

        # 隐藏窗口
        if hidewindow:
            self.root.withdraw()

        error = self.applyHotkeys(self.blackoutHotkey, self.restoreHotkey)
        if error:
            messagebox.showerror('快捷键注册失败', error, parent=self.root)
        elif hidewindow and self.isStartup.get() and self.autoBlackoutOnLogon.get():
            self.root.after(0, self.startLogonBlackout)
        self.hotkeyPoll = self.root.after(50, self.pollHotkeys)

    def applyHotkeys(self, blackout, restore, *, save=False):
        required = dict.fromkeys((blackout, restore))
        added = {}
        error = None
        for shortcut in required:
            if shortcut in self.registeredHotkeys:
                continue
            hook = SystemHotkey(onTrigger=lambda shortcut=shortcut: self.hotkeyEvents.put(shortcut))
            if not hook.start(*shortcut):
                error = f'无法注册 {formatHotkey(shortcut)}（Windows 错误 {hook.lastError}）。请换一个组合键。'
                break
            added[shortcut] = hook
        if error is None and save:
            try:
                setBlackoutHotkeys(blackout, restore)
            except OSError as exception:
                error = f'保存快捷键失败：{exception}'
        if error:
            for hook in added.values():
                hook.stop()
            return error

        if LEGACY_HOTKEY not in required:
            required[LEGACY_HOTKEY] = None
            if LEGACY_HOTKEY not in self.registeredHotkeys:
                legacy = SystemHotkey(onTrigger=lambda: self.hotkeyEvents.put(LEGACY_HOTKEY))
                if legacy.start(*LEGACY_HOTKEY):
                    added[LEGACY_HOTKEY] = legacy

        for shortcut, hook in self.registeredHotkeys.items():
            if shortcut not in required:
                hook.stop()
        self.registeredHotkeys = {
            shortcut: hook for shortcut, hook in self.registeredHotkeys.items() if shortcut in required
        }
        self.registeredHotkeys.update(added)
        self.blackoutHotkey, self.restoreHotkey = blackout, restore
        self.resetBlackoutButtons()
        return None

    def resetBlackoutButtons(self):
        self.hardwareShortcut = None
        if LEGACY_HOTKEY in self.registeredHotkeys and LEGACY_HOTKEY not in (self.blackoutHotkey, self.restoreHotkey):
            self.hardwareShortcut = LEGACY_HOTKEY
        label = '硬件黑屏'
        if self.hardwareShortcut:
            label += f' ({formatHotkey(self.hardwareShortcut)})'
        self.hardwareButton.config(text=label, state=tk.NORMAL)
        self.hangupButton.config(text=f'挂机黑屏 ({formatHotkey(self.blackoutHotkey)})', state=tk.NORMAL)

    def pollHotkeys(self):
        while True:
            try:
                shortcut = self.hotkeyEvents.get_nowait()
            except Empty:
                break
            self.handleHotkey(shortcut)
        self.hotkeyPoll = self.root.after(50, self.pollHotkeys)

    def handleHotkey(self, shortcut):
        if shortcut not in self.registeredHotkeys or self.isQuitting:
            return
        if self.hotkeyDialog is not None:
            self.hotkeyDialog.capture(shortcut)
            return
        if self.isRunningBlackout:
            if shortcut == self.restoreHotkey or (not self.gaming and shortcut == self.hardwareShortcut):
                self.toggleBlackout()
        elif shortcut == self.hardwareShortcut:
            self.toggleBlackout(gaming=False)
        elif shortcut == self.blackoutHotkey:
            self.toggleBlackout()

    def openHotkeySettings(self):
        if self.isRunningBlackout or self.hotkeyDialog is not None:
            return
        self.hotkeyDialog = HotkeySettingsDialog(
            self.root, self.blackoutHotkey, self.restoreHotkey,
            onSave=lambda blackout, restore: self.applyHotkeys(blackout, restore, save=True),
            onClose=self.closeHotkeySettings,
        )

    def closeHotkeySettings(self):
        self.hotkeyDialog = None

    def setupWindowIcon(self):
        '''设置 Tkinter 窗口和任务栏图标'''
        if os.path.exists(self.iconPath):
            try:
                self.root.iconbitmap(self.iconPath)
            except Exception as e:
                print(f'窗口图标加载失败: {e}')

    def updateProgressText(self, text, color='orange'):
        '''线程安全的状态文本更新方法'''
        self.root.after(0, lambda: self.statusLabel.config(text=text, foreground=color))

    def initSystemTray(self):
        enumList = [
            pystray.MenuItem('硬件黑屏 / 恢复显示', lambda icon, item: self.root.after(0, self.hardwareButton.invoke)),
            pystray.MenuItem('挂机黑屏 / 恢复内屏', lambda icon, item: self.root.after(0, self.hangupButton.invoke)),
            pystray.MenuItem('退出程序', lambda icon, item: self.root.after(0, self.quitApp))
        ]
        self.systemTray = SystemTray(self.root, self.iconPath, self.fullName, enumList)

    def quitApp(self):
        self.isQuitting = True
        if self.isRunningBlackout:
            self.blackoutStopEvent.set()
            return
        if self.hotkeyPoll is not None:
            self.root.after_cancel(self.hotkeyPoll)
        for hook in self.registeredHotkeys.values():
            hook.stop()
        if self.systemTray is not None:
            self.systemTray.stopSystemTray()
        self.root.destroy()

    def initUi(self):
        # 顶栏控制面板
        self.topPanel = ttk.Frame(self.root, padding=10)
        self.topPanel.grid(row=0, column=0, sticky='ew')

        self.hardwareButton = ttk.Button(
            self.topPanel, text='硬件黑屏', state=tk.DISABLED,
            command=lambda: self.toggleBlackout(gaming=False)
        )
        self.hardwareButton.grid(row=0, column=0, padx=5, sticky='ew')
        self.hangupButton = ttk.Button(
            self.topPanel, text='挂机黑屏', state=tk.DISABLED,
            command=self.toggleBlackout
        )
        self.hangupButton.grid(row=0, column=1, padx=5, sticky='ew')

        self.hotkeySettingsButton = ttk.Button(self.topPanel, text='自定义快捷键', command=self.openHotkeySettings)
        self.hotkeySettingsButton.grid(row=1, column=0, padx=5, pady=(6, 0), sticky='ew')

        self.refreshButton = ttk.Button(self.topPanel, text='刷新阻止程序', command=self.refreshBlockerStatus)
        self.refreshButton.grid(row=1, column=1, padx=5, pady=(6, 0), sticky='ew')
        self.topPanel.columnconfigure((0, 1), weight=1)

        # 中央诊断显示区
        self.middlePanel = ttk.LabelFrame(self.root, text='阻止系统定时息屏的程序：', padding=10)
        self.middlePanel.grid(row=1, column=0, sticky='nsew', padx=10, pady=(5, 10))
        self.middlePanel.columnconfigure(0, weight=1)
        self.middlePanel.rowconfigure(0, weight=1)

        self.displayArea = tk.Text(self.middlePanel, wrap=tk.WORD, font=('Consolas', 10))
        self.scrollBar = ttk.Scrollbar(self.middlePanel, orient=tk.VERTICAL, command=self.displayArea.yview)
        self.displayArea.configure(yscrollcommand=self.scrollBar.set)

        self.displayArea.grid(row=0, column=0, sticky='nsew')
        self.scrollBar.grid(row=0, column=1, sticky='ns')

        # 底部设置开机自启动
        self.bottomPanel = ttk.Frame(self.root, padding=10)
        self.bottomPanel.grid(row=2, column=0, sticky='ew', padx=10, pady=(5, 10))

        isStartup, err = StartupManager.checkStartup()
        if err is not None:
            isStartup = False
        try:
            autoBlackout = getAutoBlackoutOnLogon()
        except OSError as error:
            autoBlackout = False
            messagebox.showerror('错误', f'读取登录黑屏设置失败：{error}', parent=self.root)
        self.isStartup = tk.BooleanVar(value=isStartup)
        self.startupCheckbutton = ttk.Checkbutton(self.bottomPanel, text='开机自启动', variable=self.isStartup, command=self.toggleStartup)
        self.startupCheckbutton.grid(row=0, column=0, sticky='w', padx=5)

        self.autoBlackoutOnLogon = tk.BooleanVar(value=isStartup and autoBlackout)
        self.autoBlackoutCheckbutton = ttk.Checkbutton(
            self.bottomPanel, text='登录后自动关闭内屏', variable=self.autoBlackoutOnLogon,
            command=self.toggleAutoBlackoutOnLogon,
            state=tk.NORMAL if isStartup else tk.DISABLED,
        )
        self.autoBlackoutCheckbutton.grid(row=0, column=1, sticky='w', padx=5)

        self.statusLabel = ttk.Label(self.bottomPanel, text='就绪', foreground='gray')
        self.statusLabel.grid(row=1, column=0, columnspan=2, sticky='w', padx=5, pady=(6, 0))

    def toggleAutoBlackoutOnLogon(self):
        enabled = self.autoBlackoutOnLogon.get()
        try:
            setAutoBlackoutOnLogon(enabled)
        except OSError as error:
            self.autoBlackoutOnLogon.set(not enabled)
            messagebox.showerror('错误', f'保存登录黑屏设置失败：{error}', parent=self.root)

    def startLogonBlackout(self):
        self.triggerBlackout(
            startDelay=15, internalOnly=True,
            delayMessage=f'15 秒后关闭内屏，按 {formatHotkey(self.restoreHotkey)} 取消',
        )

    def toggleStartup(self):
        if self.isStartup.get():
            res, err = StartupManager.setStartup()
            if err is not None:
                self.isStartup.set(False)
                messagebox.showerror("错误", f"设置开机自启动失败: {err}")
        else:
            res, err = StartupManager.unsetStartup()
            if err is not None:
                self.isStartup.set(True)
                messagebox.showerror("错误", f"取消开机自启动失败: {err}")
            elif self.autoBlackoutOnLogon.get():
                self.autoBlackoutOnLogon.set(False)
                self.toggleAutoBlackoutOnLogon()
        self.autoBlackoutCheckbutton.config(state=tk.NORMAL if self.isStartup.get() else tk.DISABLED)

    def toggleBlackout(self, *, gaming=True):
        if self.isRunningBlackout:
            self.blackoutStopEvent.set()
            self.hardwareButton.config(state=tk.DISABLED)
            self.hangupButton.config(state=tk.DISABLED)
        elif self.registeredHotkeys and self.hotkeyDialog is None:
            self.triggerBlackout(gaming=gaming, startDelay=5 if gaming else 0)

    def triggerBlackout(self, *, gaming=True, startDelay=0, delayMessage=None, internalOnly=False):
        '''立即启动黑屏序列'''
        if self.isRunningBlackout or not self.registeredHotkeys:
            return

        self.isRunningBlackout = True
        self.gaming = gaming
        self.blackoutStopEvent = threading.Event()
        active, other = (self.hangupButton, self.hardwareButton) if gaming else (self.hardwareButton, self.hangupButton)
        other.config(state=tk.DISABLED)
        restore = self.restoreHotkey if gaming else self.hardwareShortcut or self.restoreHotkey
        active.config(text=f'恢复显示 ({formatHotkey(restore)})', state=tk.NORMAL)
        if gaming and not internalOnly:
            delayMessage = f'5 秒后挂机黑屏，按 {formatHotkey(restore)} 取消或恢复'
        self.hotkeySettingsButton.config(state=tk.DISABLED)
        self.statusLabel.config(text='正在初始化…', foreground='orange')
        
        executeBlackoutSequence(
            onProgressCallback=self.updateProgressText,
            onCompleteCallback=self.onBlackoutComplete,
            onErrorCallback=self.onBlackoutError,
            stopEvent=self.blackoutStopEvent,
            gaming=gaming,
            internalOnly=internalOnly,
            startDelay=startDelay,
            delayMessage=delayMessage,
        )

    def onBlackoutError(self, errorMsg):
        '''黑屏执行异常时的回调'''
        self.root.after(0, lambda: messagebox.showerror("错误", f"黑屏过程中发生错误:\n{errorMsg}"))

    def onBlackoutComplete(self):
        self.root.after(0, self.resetUiState)

    def resetUiState(self):
        self.isRunningBlackout = False
        self.blackoutStopEvent = None
        if self.isQuitting:
            self.quitApp()
            return
        self.resetBlackoutButtons()
        self.hotkeySettingsButton.config(state=tk.NORMAL)
        self.statusLabel.config(text='就绪', foreground='gray')

    def refreshBlockerStatus(self):
        if not self.isRunningBlackout:
            self.statusLabel.config(text='正在检测...', foreground='blue')
        self.refreshButton.config(state=tk.DISABLED)
        threading.Thread(target=self.asyncFetchWorker, daemon=True).start()

    def asyncFetchWorker(self):
        requestData = fetchPowerRequests()
        self.root.after(0, self.updateUiDisplay, requestData)

    def updateUiDisplay(self, requestData):
        self.displayArea.config(state=tk.NORMAL)
        self.displayArea.delete('1.0', tk.END)

        if 'ERROR' in requestData:
            self.displayArea.insert(tk.END, '\n'.join(requestData['ERROR']))

        hasActiveBlocker = False
        targetCategories = [
            ('DISPLAY', '【显示器 (阻止息屏)】'),
            ('SYSTEM', '【系统 (阻止休眠)】'),
            ('AWAYMODE', '【离开模式】'),
            ('EXECUTION', '【执行状态】'),
            ('PERFBOOST', '【性能提升】')
        ]

        for catKey, catTitle in targetCategories:
            categoryItems = requestData.get(catKey, [])
            if categoryItems:
                hasActiveBlocker = True
                self.displayArea.insert(tk.END, f'{catTitle}\n', 'categoryHeader')
                for itemDetail in categoryItems:
                    self.displayArea.insert(tk.END, f'  • {itemDetail}\n')
                self.displayArea.insert(tk.END, '\n')

        if not hasActiveBlocker:
            self.displayArea.insert(tk.END, '当前没有任何程序阻止显示器息屏或系统休眠。\n', 'cleanState')

        self.displayArea.tag_config('categoryHeader', font=('Consolas', 10, 'bold'), foreground='#0056b3')
        self.displayArea.tag_config('cleanState', foreground='green')

        self.displayArea.config(state=tk.DISABLED)
        if not self.isRunningBlackout:
            self.statusLabel.config(text='就绪', foreground='gray')
        self.refreshButton.config(state=tk.NORMAL)
