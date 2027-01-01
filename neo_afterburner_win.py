"""Windows bridge for an existing MSI Afterburner instance. No elevation."""
import ctypes as ct
import logging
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
THERMAL = HEADER + 55
FLAGS = 6
LINK_THERMAL = 0x4
LIMITS = {
    "power": (POWER, 0x400, 0x20000),
    "temperature": (THERMAL, 0x2000, 0x20001),
}
log = logging.getLogger("forge-neo-afterburner")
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
            (POWER + 4 - HEADER) * 4 <= stride <= 65536 and stride % 4 == 0):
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
        # MACM 2.0 entries can end before the temperature fields.
        prefix = min(stride, THERMAL + 4 - HEADER)
        view = ct.c_int32 * (HEADER + prefix + (count - 1) * stride)
        addr = map_view(obj, access, 0, 0, ct.sizeof(view))
        if not addr:
            raise ct.WinError(ct.get_last_error())
        try:
            yield view.from_address(addr), dims
        finally:
            unmap(addr)


def validate(data, dims, key):
    count, stride, master = dims
    offset, flag, version = LIMITS[key]
    if layout(data) != dims or len(data) < offset + 4 + (count - 1) * stride:
        raise RuntimeError("MACM layout changed or truncated")
    if data[1] < version or HEADER + stride < offset + 4:
        raise RuntimeError(f"MACM does not support the {key} limit")
    supported = [i for i in range(count) if data[HEADER + i * stride] & flag]
    if supported != [master]:
        raise RuntimeError(f"Only the master GPU must support the {key} limit")
    field = offset + master * stride
    current, low, high, default = data[field:field + 4]
    if not (0 <= low <= current <= high and low <= default <= high and current > 0):
        raise RuntimeError(f"Unexpected MACM {key} limit values")
    return field


def _exchange(keys, plan, on_sent=None):
    """Plan and validate all changes under one lock, then send one FLUSH."""
    deadline = time.monotonic() + 5
    pending = False
    notified = False
    with mapping(READ | WRITE) as (data, dims):
        while True:
            with locked():
                if not data[COMMAND]:
                    fields = {key: validate(data, dims, key) for key in keys}
                    current = {key: data[pos] for key, pos in fields.items()}
                    if pending:
                        return current
                    if "temperature" in fields and data[FLAGS] & LINK_THERMAL:
                        raise RuntimeError("Unlink Temp Limit and Power Limit in Afterburner first")
                    changes = plan(current, dims)
                    if not changes:
                        return current
                    for key, value in changes.items():
                        pos = fields[key]
                        if type(value) is not int or not data[pos + 1] <= value <= data[pos + 2]:
                            raise ValueError(f"{key} limit {value} outside the GPU's supported range")
                    for key, value in changes.items():
                        data[fields[key]] = value
                    data[COMMAND] = FLUSH
                    pending = True
                    if on_sent:
                        on_sent(current, changes, dims)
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


def exchange(expected=None, target=None, on_sent=None):
    """Keep the original power-only compare-and-set API for standalone callers."""
    def plan(current, dims):
        if target is None:
            return {}
        if current["power"] != expected:
            raise RuntimeError("Power limit changed, leaving it alone")
        return {"power": target}

    sent = (lambda *_: on_sent()) if on_sent else None
    return _exchange(["power"], plan, sent)["power"]


def lower_limits(targets, arm):
    """Save only limits actually lowered. Arm cleanup before waiting for readback."""
    if not targets:
        return

    def lower(current, dims):
        return {key: value for key, value in targets.items() if value < current[key]}

    def sent(before, changed, original_dims):
        def restore():
            wanted = {}

            def select(current, dims):
                if dims != original_dims:
                    raise RuntimeError("MACM adapter layout changed during generation")
                for key, applied in changed.items():
                    if current[key] == applied:
                        wanted[key] = before[key]
                    elif current[key] != before[key]:
                        log.warning("Leaving manually changed %s limit at %s", key, current[key])
                return wanted

            actual = _exchange(changed, select)
            for key, value in wanted.items():
                if actual[key] != value:
                    raise RuntimeError(f"Expected {key} limit {value}, read back {actual[key]}")
            log.info("Restored limits: %s", wanted)

        arm(restore)
        log.info("Requested limits: %s (previously %s)", changed, before)

    actual = _exchange(targets, lower, sent)
    for key, target in targets.items():
        if actual[key] > target:
            log.warning("Requested %s limit %s, read back %s", key, target, actual[key])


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
