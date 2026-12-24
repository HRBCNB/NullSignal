"""Read and apply Windows desktop display paths."""

import ctypes
from ctypes import wintypes
import time
import winreg

user32 = ctypes.windll.user32
cfgmgr = ctypes.windll.cfgmgr32

QDC_ALL_PATHS = 0x00000001
QDC_ONLY_ACTIVE_PATHS = 0x00000002
SDC_APPLY = 0x00000080
SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x00000020
SDC_ALLOW_CHANGES = 0x00000400
SDC_VALIDATE = 0x00000040
DISPLAYCONFIG_PATH_ACTIVE = 0x00000001
DISPLAYCONFIG_PATH_MODE_IDX_INVALID = 0xFFFFFFFF
DISPLAYCONFIG_DEVICE_INFO_GET_ADAPTER_NAME = 4
DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE = 1
DISPLAYCONFIG_PIXELFORMAT_32BPP = 4
VIRTUAL_RESOLUTION = (1920, 1080)
INTERNAL_OUTPUTS = {6, 11, 13, 0x80000000}  # LVDS, eDP, embedded UDI, internal
ERROR_INSUFFICIENT_BUFFER = 122
RETRYABLE_DISPLAY_ERRORS = {31, 1610}
DISPLAY_CLASS_GUID = '{4d36e968-e325-11ce-bfc1-08002be10318}'
CM_GETIDLIST_FILTER_PRESENT = 0x100
CM_GETIDLIST_FILTER_CLASS = 0x200
CR_BUFFER_SMALL = 0x1A


class LUID(ctypes.Structure):
    _fields_ = [('low', wintypes.DWORD), ('high', wintypes.LONG)]


class SourceInfo(ctypes.Structure):
    _fields_ = [
        ('adapterId', LUID), ('id', wintypes.UINT), ('modeIndex', wintypes.UINT),
        ('statusFlags', wintypes.UINT),
    ]


class Rational(ctypes.Structure):
    _fields_ = [('numerator', wintypes.UINT), ('denominator', wintypes.UINT)]


class TargetInfo(ctypes.Structure):
    _fields_ = [
        ('adapterId', LUID), ('id', wintypes.UINT), ('modeIndex', wintypes.UINT),
        ('outputTechnology', wintypes.UINT), ('rotation', wintypes.UINT),
        ('scaling', wintypes.UINT), ('refreshRate', Rational),
        ('scanLineOrdering', wintypes.UINT), ('available', wintypes.BOOL),
        ('statusFlags', wintypes.UINT),
    ]


class DisplayPath(ctypes.Structure):
    _fields_ = [('source', SourceInfo), ('target', TargetInfo), ('flags', wintypes.UINT)]


class SourceMode(ctypes.Structure):
    _fields_ = [
        ('width', wintypes.UINT), ('height', wintypes.UINT),
        ('pixelFormat', wintypes.UINT), ('position', wintypes.POINT),
    ]


class ModeData(ctypes.Union):
    # Keep the full 48-byte target mode intact when restoring the original desktop.
    _fields_ = [('source', SourceMode), ('raw', ctypes.c_uint64 * 6)]


class ModeInfo(ctypes.Structure):
    _fields_ = [
        ('kind', wintypes.UINT), ('id', wintypes.UINT), ('adapterId', LUID),
        ('mode', ModeData),
    ]


class AdapterName(ctypes.Structure):
    _fields_ = [
        ('kind', wintypes.UINT), ('size', wintypes.UINT), ('adapterId', LUID),
        ('id', wintypes.UINT), ('devicePath', wintypes.WCHAR * 128),
    ]


class TargetName(ctypes.Structure):
    _fields_ = [
        ('kind', wintypes.UINT), ('size', wintypes.UINT), ('adapterId', LUID),
        ('id', wintypes.UINT), ('flags', wintypes.UINT), ('technology', wintypes.UINT),
        ('maker', wintypes.WORD), ('product', wintypes.WORD), ('connector', wintypes.UINT),
        ('name', wintypes.WCHAR * 64), ('devicePath', wintypes.WCHAR * 128),
    ]


def monitorParent(instance):
    device = wintypes.DWORD()
    parent = wintypes.DWORD()
    name = ctypes.create_unicode_buffer(200)
    if cfgmgr.CM_Locate_DevNodeW(ctypes.byref(device), instance, 0):
        return ''
    if cfgmgr.CM_Get_Parent(ctypes.byref(parent), device, 0):
        return ''
    if cfgmgr.CM_Get_Device_IDW(parent, name, len(name), 0):
        return ''
    return name.value.casefold()


def queryDisplays(flags=QDC_ONLY_ACTIVE_PATHS):
    for _ in range(5):
        pathCount = wintypes.UINT()
        modeCount = wintypes.UINT()
        result = user32.GetDisplayConfigBufferSizes(flags, ctypes.byref(pathCount), ctypes.byref(modeCount))
        if result:
            raise ctypes.WinError(result)
        paths = (DisplayPath * pathCount.value)()
        modes = (ModeInfo * modeCount.value)()
        result = user32.QueryDisplayConfig(flags, ctypes.byref(pathCount), paths,
                                           ctypes.byref(modeCount), modes, None)
        if result == 0:
            return paths[:pathCount.value], modes[:modeCount.value]
        if result != ERROR_INSUFFICIENT_BUFFER:
            raise ctypes.WinError(result)
    raise ctypes.WinError(ERROR_INSUFFICIENT_BUFFER)


def isInternal(path):
    return path.target.outputTechnology in INTERNAL_OUTPUTS


def deviceHardwareIds(instance):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, 'SYSTEM\\CurrentControlSet\\Enum\\' + instance) as key:
            ids, kind = winreg.QueryValueEx(key, 'HardwareID')
            return {device.casefold() for device in ids} if kind == winreg.REG_MULTI_SZ else set()
    except FileNotFoundError:
        return set()


def presentDisplayAdapters(hardwareId):
    flags = CM_GETIDLIST_FILTER_PRESENT | CM_GETIDLIST_FILTER_CLASS
    for _ in range(5):
        length = wintypes.ULONG()
        result = cfgmgr.CM_Get_Device_ID_List_SizeW(ctypes.byref(length), DISPLAY_CLASS_GUID, flags)
        if result:
            break
        buffer = ctypes.create_unicode_buffer(length.value)
        result = cfgmgr.CM_Get_Device_ID_ListW(DISPLAY_CLASS_GUID, buffer, length.value, flags)
        if result == 0:
            return {
                instance.casefold()
                for instance in buffer[:].split('\0')
                if instance and hardwareId.casefold() in deviceHardwareIds(instance)
            }
        if result != CR_BUFFER_SMALL:
            break
    raise RuntimeError(f'查询显示适配器失败（Configuration Manager 0x{result:02X}）。')


def adapterInstanceId(path):
    # Hybrid graphics can report the rendering GPU and HDMI even for an IDD monitor.
    target = TargetName(kind=2, size=ctypes.sizeof(TargetName),
                        adapterId=path.target.adapterId, id=path.target.id)
    if not user32.DisplayConfigGetDeviceInfo(ctypes.byref(target)) and target.devicePath:
        parent = monitorParent('\\'.join(target.devicePath[4:].split('#')[:3]))
        if parent:
            return parent
    name = AdapterName(kind=DISPLAYCONFIG_DEVICE_INFO_GET_ADAPTER_NAME,
                       size=ctypes.sizeof(AdapterName), adapterId=path.target.adapterId)
    if user32.DisplayConfigGetDeviceInfo(ctypes.byref(name)):
        return ''
    return '\\'.join(name.devicePath[4:].split('#')[:3]).casefold()


def isGameViewer(path):
    adapter = adapterInstanceId(path)
    if not adapter:
        return False
    try:
        return r'root\gamevieweridddriver' in deviceHardwareIds(adapter)
    except OSError:
        return False


def targetKey(path):
    adapter = path.target.adapterId
    return adapter.high, adapter.low, path.target.id


def setPaths(paths, modes, flags):
    pathArray = (DisplayPath * len(paths))(*paths)
    modeArray = (ModeInfo * len(modes))(*modes) if modes else None
    return user32.SetDisplayConfig(len(paths), pathArray, len(modes), modeArray,
                                   flags | SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES)


def withoutModes(path):
    path = DisplayPath.from_buffer_copy(path)
    path.flags = DISPLAYCONFIG_PATH_ACTIVE
    path.source.modeIndex = DISPLAYCONFIG_PATH_MODE_IDX_INVALID
    path.target.modeIndex = DISPLAYCONFIG_PATH_MODE_IDX_INVALID
    return path


def applyWithoutInternal(paths, stopEvent, virtualAdapters=None, *, resolution=None):
    if not paths:
        raise RuntimeError('没有可用的外接或虚拟显示器，已停止切屏。')
    paths = [withoutModes(path) for path in paths]
    expected = {targetKey(path) for path in paths}
    modes = []
    if resolution:
        source = paths[0].source
        source.modeIndex = 0
        mode = ModeInfo(kind=DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE, id=source.id, adapterId=source.adapterId)
        mode.mode.source = SourceMode(*resolution, DISPLAYCONFIG_PIXELFORMAT_32BPP)
        modes.append(mode)
    result = setPaths(paths, modes, SDC_VALIDATE)
    if not result:
        result = setPaths(paths, modes, SDC_APPLY)
    if result:
        raise ctypes.WinError(result)
    # Windows can renumber an indirect monitor when it becomes the primary display.
    deadline = time.monotonic() + 5
    matches = 0
    detail = '没有活动屏幕'
    while not stopEvent.wait(0.2):
        try:
            active, activeModes = queryDisplays()
            if virtualAdapters:
                adapters = {adapterInstanceId(path) for path in active}
                matched = bool(active) and adapters <= virtualAdapters and not any(map(isInternal, active))
            else:
                matched = {targetKey(path) for path in active} == expected
            detail = f'活动屏幕 {len(active)} 个，内屏 {sum(map(isInternal, active))} 个'
            if matched and resolution:
                index = active[0].source.modeIndex
                matched = len(active) == 1 and index < len(activeModes)
                if matched:
                    actual = activeModes[index].mode.source
                    matched = (actual.width, actual.height) == resolution
                    detail = f'虚拟屏实际分辨率 {actual.width}×{actual.height}，目标 1920×1080'
        except OSError as error:
            matched = False
            detail = str(error)
        matches = matches + 1 if matched else 0
        if matches >= 2:
            return True
        if time.monotonic() >= deadline:
            raise RuntimeError(f'切屏后 5 秒仍未稳定（{detail}），正在恢复显示。')
    return False


def switchToVirtualDisplay(stopEvent, usbAdapters, previousTargets):
    # A newly attached IDD can take several seconds to expose an available path.
    deadline = time.monotonic() + 12
    lastError = None
    while not stopEvent.is_set():
        paths, _ = queryDisplays(QDC_ALL_PATHS)
        for path in paths:
            if not path.target.available or isInternal(path):
                continue
            if targetKey(path) in previousTargets or adapterInstanceId(path) not in usbAdapters:
                continue
            try:
                return applyWithoutInternal([path], stopEvent, usbAdapters, resolution=VIRTUAL_RESOLUTION)
            except OSError as error:
                if error.winerror not in RETRYABLE_DISPLAY_ERRORS:
                    raise
                lastError = error
        if time.monotonic() >= deadline:
            detail = f'（Windows 错误 {lastError.winerror}）' if lastError else ''
            raise RuntimeError(f'虚拟显示驱动没有提供可用的显示路径{detail}。')
        stopEvent.wait(0.25)
    return False
