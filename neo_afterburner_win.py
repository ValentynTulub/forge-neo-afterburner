"""Windows bridge for an existing MSI Afterburner instance. No elevation."""
import ctypes as ct
import subprocess
import time
from contextlib import contextmanager
from ctypes.wintypes import BOOL, DWORD, HANDLE, HWND, LPCWSTR, UINT
from pathlib import Path

kernel = ct.WinDLL("kernel32", use_last_error=True)
user = ct.WinDLL("user32", use_last_error=True)


def bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.argtypes, fn.restype = args, result
    return fn


open_map = bind(kernel, "OpenFileMappingW", HANDLE, DWORD, BOOL, LPCWSTR)
map_view = bind(kernel, "MapViewOfFile", ct.c_void_p, HANDLE, DWORD, DWORD, DWORD, ct.c_size_t)
unmap = bind(kernel, "UnmapViewOfFile", BOOL, ct.c_void_p)
create_mutex = bind(kernel, "CreateMutexExW", HANDLE, ct.c_void_p, LPCWSTR, DWORD, DWORD)
wait = bind(kernel, "WaitForSingleObject", DWORD, HANDLE, DWORD)
release = bind(kernel, "ReleaseMutex", BOOL, HANDLE)
close = bind(kernel, "CloseHandle", BOOL, HANDLE)
find_window = bind(user, "FindWindowW", HWND, LPCWSTR, LPCWSTR)
register = bind(user, "RegisterWindowMessageW", UINT, LPCWSTR)
post = bind(user, "PostMessageW", BOOL, HWND, UINT, ct.c_size_t, ct.c_ssize_t)

EXE = Path(r"C:\Program Files (x86)\MSI Afterburner\MSIAfterburner.exe")
# MACMSharedMemory.h, v2.x. Offsets in DWORDs. Bound the view before accessing GPU entries.
HEADER = 9
COMMAND = 8
POWER = HEADER + 43
PREFIX = ct.c_int32 * (POWER + 4)
FLUSH = 0x00AB0001
READ, WRITE = 4, 2


@contextmanager
def handle(value):
    if not value:
        raise ct.WinError(ct.get_last_error())
    try:
        yield value
    finally:
        close(value)


@contextmanager
def locked():
    # SYNCHRONIZE | MUTEX_MODIFY_STATE, also when Afterburner owns the object.
    with handle(create_mutex(None, r"Global\Access_MACMSharedMemory", 0, 0x100001)) as mutex:
        status = wait(mutex, 1000)
        if status not in (0, 0x80):
            raise RuntimeError(f"MACM lock unavailable ({status})")
        try:
            if status:
                raise RuntimeError("Abandoned MACM lock")
            yield
        finally:
            release(mutex)


def layout(data):
    signature, version, size, count, stride, master = data[:6]
    if signature != 0x4D41434D or version >> 16 != 2 or size != HEADER * 4:
        raise RuntimeError("Uninitialized or unsupported MACM header")
    if not (1 <= count <= 32 and 0 <= master < count and
            ct.sizeof(PREFIX) - size <= stride <= 65536 and stride % 4 == 0):
        raise RuntimeError("Invalid MACM layout")
    return count, stride // 4, master


@contextmanager
def mapping(access):
    with handle(open_map(access, False, "MACMSharedMemory")) as obj:
        header = map_view(obj, READ, 0, 0, HEADER * 4)
        if not header:
            raise ct.WinError(ct.get_last_error())
        try:
            with locked():
                dims = layout((ct.c_int32 * HEADER).from_address(header))
        finally:
            unmap(header)
        count, stride, _ = dims
        view = ct.c_int32 * (POWER + 4 + (count - 1) * stride)
        addr = map_view(obj, access, 0, 0, ct.sizeof(view))
        if not addr:
            raise ct.WinError(ct.get_last_error())
        try:
            yield view.from_address(addr), dims
        finally:
            unmap(addr)


def validate(data, dims):
    count, stride, master = dims
    if layout(data) != dims or len(data) < POWER + 4 + (count - 1) * stride:
        raise RuntimeError("MACM layout changed or truncated")
    supported = [i for i in range(count) if data[HEADER + i * stride] & 0x400]
    if supported != [master]:
        raise RuntimeError("Select the sole power-capable GPU as MACM master")
    power = POWER + master * stride
    current, low, high, default = data[power:power + 4]
    if not (0 <= low <= current <= high and low <= default <= high and current > 0):
        raise RuntimeError("Unexpected MACM power limit values")
    return current, power


def exchange(expected=None, target=None, on_sent=None):
    """Compare and set under the SDK mutex, then wait outside it for readback."""
    deadline = time.monotonic() + 5
    pending = False
    notified = False
    with mapping(READ | WRITE) as (data, dims):
        while True:
            with locked():
                current, power = validate(data, dims)
                if not data[COMMAND]:
                    if pending or target is None:
                        return current
                    if current != expected:
                        raise RuntimeError(f"Power limit changed to {current}%, leaving it alone")
                    if not data[power + 1] <= target <= data[power + 2]:
                        raise ValueError(f"{target}% outside the GPU's supported range")
                    data[power] = target
                    data[COMMAND] = FLUSH
                    pending = True
                    if on_sent:
                        on_sent()
            if pending and not notified:
                # SDK notification accelerates the next hardware polling cycle.
                notified = True
                window = find_window(None, "MSI Afterburner ")
                message = register("MACMCmdNotification")
                if window and message:
                    post(window, message, 0, 0)
            if time.monotonic() >= deadline:
                raise TimeoutError("Afterburner did not clear the MACM command in 5 seconds")
            time.sleep(0.05)


def profile(slot, on_sent=None):
    if slot not in ("1", "2", "3", "4", "5"):
        raise ValueError("Select a saved Afterburner slot from 1 to 5")
    # Never intentionally start a new session. CreateProcess cannot ask for elevation.
    with handle(open_map(READ, False, "MACMSharedMemory")):
        child = subprocess.Popen([str(EXE), f"-Profile{slot}"], cwd=EXE.parent,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        if on_sent:
            on_sent()
        if child.wait(timeout=5):
            raise RuntimeError(f"Afterburner exited with code {child.returncode}")
