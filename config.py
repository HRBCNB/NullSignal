"""
file: config.py
description: 路径与常量配置
author: IYATT-yx
copyright:  Copyright (c) 2026 IYATT-yx.
            Licensed under the MIT License. See LICENSE file in the project root for full license information.
"""
import os
import winreg
from systemhotkey import DEFAULT_HOTKEY, isValidHotkey

SETTINGS_KEY = r'Software\NullSignal'
AUTO_BLACKOUT_VALUE = 'AutoBlackoutOnLogon'
HOTKEYS_VALUE = 'BlackoutHotkeys'

def getBlackoutHotkeys():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SETTINGS_KEY) as key:
            value, valueType = winreg.QueryValueEx(key, HOTKEYS_VALUE)
        if valueType == winreg.REG_SZ:
            blackoutMods, blackoutKey, wakeMods, wakeKey = map(int, value.split(','))
            if isValidHotkey(blackoutMods, blackoutKey) and isValidHotkey(wakeMods, wakeKey):
                return (blackoutMods, blackoutKey), (wakeMods, wakeKey)
    except (FileNotFoundError, ValueError):
        pass
    return DEFAULT_HOTKEY, DEFAULT_HOTKEY

def setBlackoutHotkeys(blackout, wake):
    value = ','.join(map(str, (*blackout, *wake)))
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, SETTINGS_KEY) as key:
        winreg.SetValueEx(key, HOTKEYS_VALUE, 0, winreg.REG_SZ, value)

def getAutoBlackoutOnLogon():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SETTINGS_KEY) as key:
            value, valueType = winreg.QueryValueEx(key, AUTO_BLACKOUT_VALUE)
            return valueType == winreg.REG_DWORD and value == 1
    except FileNotFoundError:
        return False

def setAutoBlackoutOnLogon(enabled):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, SETTINGS_KEY) as key:
        winreg.SetValueEx(key, AUTO_BLACKOUT_VALUE, 0, winreg.REG_DWORD, int(enabled))

def getBaseDir():
    '''获取当前程序运行根目录'''
    return os.path.dirname(os.path.abspath(__file__))

def getDriverDir():
    '''获取 usbmmidd_v2 驱动目录路径'''
    return os.path.join(getBaseDir(), 'usbmmidd_v2')

def getIconPath():
    '''获取图标路径'''
    return os.path.join(getBaseDir(), 'icon.ico')
