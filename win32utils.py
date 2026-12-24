"""
file: win32utils.py
description: Win32 API、系统电源与虚拟显示驱动管理
author: IYATT-yx
copyright:  Copyright (c) 2026 IYATT-yx.
            Licensed under the MIT License. See LICENSE file in the project root for full license information.
"""
import os
import re
import subprocess
import ctypes
import threading
from config import getDriverDir
import displayconfig

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

esContinuous = 0x80000000
esSystemRequired = 0x00000001
esDisplayRequired = 0x00000002

SDC_APPLY = 0x00000080
SDC_TOPOLOGY_INTERNAL = 0x00000001

def verifyDriverFiles():
    '''检查驱动文件夹和关键文件是否存在'''
    drvDir = getDriverDir()
    requiredFiles = ['deviceinstaller64.exe', 'usbmmidd.inf']
    
    if not os.path.exists(drvDir):
        return False, f"未找到驱动目录: {drvDir}"
    
    for fileName in requiredFiles:
        filePath = os.path.join(drvDir, fileName)
        if not os.path.exists(filePath):
            return False, f"驱动关键文件缺失: {fileName}\n路径: {filePath}"
            
    return True, ""

def getVirtualAdapterIds():
    '''获取随附驱动对应的设备实例 ID。'''
    result = subprocess.run(
        ['pnputil', '/enum-devices', '/connected', '/deviceid', 'usbmmidd'],
        capture_output=True,
        text=True,
        encoding='oem',
        errors='replace',
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=15,
    )
    if result.returncode:
        raise RuntimeError(f'查询虚拟显示驱动失败（{result.returncode}）。\n{result.stderr.strip()}')
    return set(re.findall(r'(?:root|swd)\\[^\\\s]+\\\S+', result.stdout.casefold()))

def runDriverCommand(*args):
    drvDir = getDriverDir()
    result = subprocess.run(
        [os.path.join(drvDir, 'deviceinstaller64.exe'), *args],
        cwd=drvDir,
        capture_output=True,
        text=True,
        encoding='oem',
        errors='replace',
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=60,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(f'虚拟显示驱动命令 {" ".join(args)} 失败（{result.returncode}）\n{detail}')

def enableVirtualDisplay(onProgress=None):
    '''挂载/激活虚拟屏'''
    filesOk, errText = verifyDriverFiles()
    if not filesOk:
        raise FileNotFoundError(errText)
    adapterIds = getVirtualAdapterIds()
    if not adapterIds:
        if onProgress:
            onProgress('首次运行，正在向系统注入虚拟显示驱动...')
        runDriverCommand('install', 'usbmmidd.inf', 'usbmmidd')
        adapterIds = getVirtualAdapterIds()

    if onProgress:
        onProgress('正在激活虚拟显示屏...')
    runDriverCommand('enableidd', '1')
    return adapterIds

def disableVirtualDisplay():
    '''关闭虚拟显示屏'''
    runDriverCommand('enableidd', '0')

def waitForRestore(stopEvent, virtualAdapters):
    """Win+P 切回实体屏时保留用户选中的布局。"""
    physicalSamples = 0
    while not stopEvent.wait(0.5):
        try:
            paths, _ = displayconfig.queryDisplays()
        except OSError:
            physicalSamples = 0
            continue
        physical = any(
            displayconfig.isInternal(path) or (
                (adapter := displayconfig.adapterInstanceId(path))
                and adapter not in virtualAdapters and not displayconfig.isGameViewer(path)
            ) for path in paths
        )
        physicalSamples = physicalSamples + 1 if physical else 0
        if physicalSamples >= 2:
            return True
    return False

def executeBlackoutSequence(onProgressCallback=None, onCompleteCallback=None, onErrorCallback=None,
                            *, stopEvent, startDelay=0, delayMessage=None, gaming=True, internalOnly=False):
    '''手动黑屏切换到虚拟屏，登录时可只关闭内屏。'''
    def progress(message):
        if onProgressCallback:
            onProgressCallback(message)

    def worker():
        errors = []
        request = esContinuous | esSystemRequired
        if gaming:
            request |= esDisplayRequired
        wakeRequested = False
        virtualEnabled = False
        originalDisplay = None
        try:
            if startDelay:
                progress(delayMessage or f'{startDelay} 秒后黑屏，请切回游戏窗口')
                if stopEvent.wait(startDelay):
                    return
            if stopEvent.is_set():
                return
            wakeRequested = bool(kernel32.SetThreadExecutionState(request))
            if not wakeRequested:
                raise RuntimeError('无法阻止 Windows 自动睡眠。')

            paths, modes = displayconfig.queryDisplays()
            if not paths:
                raise RuntimeError('当前桌面没有可用的显示器。请在 Windows 本地桌面重试。')
            if internalOnly and not any(displayconfig.isInternal(path) for path in paths):
                progress('笔记本内屏已关闭')
                return

            externalPaths = [path for path in paths if not displayconfig.isInternal(path)]
            remotePaths = [path for path in externalPaths if displayconfig.isGameViewer(path)]
            if internalOnly and externalPaths:
                progress('正在关闭笔记本内屏…')
                originalDisplay = (paths, modes)
                if not displayconfig.applyWithoutInternal(externalPaths, stopEvent):
                    return
            elif gaming and remotePaths:
                originalDisplay = (paths, modes)
                virtualAdapters = {displayconfig.adapterInstanceId(path) for path in remotePaths}
                progress('正在切换到 UU 远程显示器…')
                if not displayconfig.applyWithoutInternal(remotePaths, stopEvent, virtualAdapters):
                    return
            else:
                previousTargets = {displayconfig.targetKey(path) for path in paths}
                virtualAdapters = enableVirtualDisplay(onProgress=progress)
                virtualEnabled = True
                originalDisplay = (paths, modes)
                progress('正在切换到虚拟显示器…')
                if not displayconfig.switchToVirtualDisplay(stopEvent, virtualAdapters, previousTargets):
                    return
            progress('挂机黑屏中' if gaming else '硬件黑屏中')
            if gaming and not internalOnly:
                if waitForRestore(stopEvent, virtualAdapters):
                    originalDisplay = None
            else:
                stopEvent.wait()
        except Exception as error:
            errors.append(str(error))
        finally:
            try:
                if originalDisplay is not None:
                    progress('正在恢复显示…')
                    result = displayconfig.setPaths(*originalDisplay, displayconfig.SDC_APPLY)
                    if result:
                        result = user32.SetDisplayConfig(0, None, 0, None, SDC_APPLY | SDC_TOPOLOGY_INTERNAL)
                    if result:
                        raise RuntimeError(f'恢复内屏失败（{result}）。请用 Win+P 选择「仅电脑屏幕」。')
                if virtualEnabled:
                    disableVirtualDisplay()
            except Exception as error:
                errors.append(str(error))
            finally:
                if wakeRequested:
                    kernel32.SetThreadExecutionState(esContinuous)
                if errors and onErrorCallback:
                    onErrorCallback('\n'.join(errors))
                if onCompleteCallback:
                    onCompleteCallback()

    threading.Thread(target=worker, daemon=True).start()
