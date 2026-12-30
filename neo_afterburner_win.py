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
# MACMSharedMemory.h, v2.x. Only map the header and first GPU up to PowerLimitDef.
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


@contextmanager
def mapping(access):
    with handle(open_map(access, False, "MACMSharedMemory")) as obj:
        addr = map_view(obj, access, 0, 0, ct.sizeof(PREFIX))
        if not addr:
            raise ct.WinError(ct.get_last_error())
        try:
            yield PREFIX.from_address(addr)
        finally:
            unmap(addr)


def validate(data):
    signature, version, size, count, stride, master = data[:6]
    if signature != 0x4D41434D or version >> 16 != 2 or size != HEADER * 4:
        raise RuntimeError("Uninitialized or unsupported MACM header")
    if count != 1 or master != 0 or stride < ct.sizeof(PREFIX) - size:
        raise RuntimeError("Power limit mode requires exactly one MACM GPU")
    if not data[HEADER] & 0x400:
        raise RuntimeError("Power limit control unavailable")
    current, low, high, default = data[POWER:POWER + 4]
    if not (0 <= low <= current <= high and low <= default <= high and current > 0):
        raise RuntimeError("Unexpected MACM power limit values")
    return current


def exchange(expected=None, target=None, on_sent=None):
    """Compare and set under the SDK mutex, then wait outside it for readback."""
    deadline = time.monotonic() + 5
    pending = False
    notified = False
    with mapping(READ | WRITE) as data:
        while True:
            with locked():
                current = validate(data)
                if not data[COMMAND]:
                    if pending or target is None:
                        return current
                    if current != expected:
                        raise RuntimeError(f"Power limit changed to {current}%, leaving it alone")
                    if not data[POWER + 1] <= target <= data[POWER + 2]:
                        raise ValueError(f"{target}% outside the GPU's supported range")
                    data[POWER] = target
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
