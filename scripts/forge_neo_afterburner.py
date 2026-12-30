"""Forge Neo integration. One profile change per outer processing session."""
import logging
import sys
import threading
from contextlib import contextmanager
from functools import wraps

import gradio as gr
from modules import script_callbacks, shared

if sys.platform == "win32":
    import neo_afterburner_win as bridge


log = logging.getLogger("forge-neo-afterburner")
OFF, POWER, PROFILES = "Off", "Power limit (SDK)", "Saved profiles (CLI)"
SLOTS = ["Unset", "1", "2", "3", "4", "5"]
SECTION = ("neo_afterburner", "MSI Afterburner")


def settings():
    def add(key, default, label, component, **args):
        shared.opts.add_option("neo_ab_" + key, shared.OptionInfo(
            default, label, component, args, section=SECTION, restrict_api=True))

    add("mode", OFF, "During generation", gr.Radio, choices=[OFF, POWER, PROFILES])
    add("limit", 70, "SDK • Power limit (%)", gr.Slider, minimum=1, maximum=100, step=1,
        info="Only lowers the limit. Restores the previous percentage after generation.")
    add("quiet", "Unset", "CLI • Generation profile", gr.Dropdown, choices=SLOTS)
    add("restore", "Unset", "CLI • Return profile", gr.Dropdown, choices=SLOTS,
        info="Uses a fixed saved slot. Unsaved adjustments will be lost.")


def begin(arm):
    opts = shared.opts
    mode = getattr(opts, "neo_ab_mode", OFF)
    if mode == POWER:
        limit = int(opts.neo_ab_limit)
        if not 1 <= limit <= 100:
            raise ValueError("Invalid power limit")
        old = bridge.exchange()
        if old <= limit:
            return None

        def restore():
            actual = bridge.exchange(limit, old)
            if actual != old:
                raise RuntimeError(f"Expected {old}%, read back {actual}%")
            log.info("Restored power limit to %s%%", old)

        actual = bridge.exchange(old, limit, on_sent=lambda: arm(restore))
        if actual == old:
            arm(None)
            log.warning("Afterburner did not apply %s%%", limit)
            return None
        if actual != limit:
            log.warning("Requested %s%%, read back %s%%. Check Afterburner.", limit, actual)
            return
        log.info("Power limit %s%% -> %s%%", old, limit)
        return

    if mode == PROFILES:
        quiet, normal = opts.neo_ab_quiet, opts.neo_ab_restore
        if quiet not in SLOTS[1:] or normal not in SLOTS[1:] or quiet == normal:
            raise ValueError("Choose two different saved profile slots")
        def restore_profile():
            bridge.profile(normal)
            log.info("Requested return profile %s", normal)

        bridge.profile(quiet, on_sent=lambda: arm(restore_profile))
        log.info("Requested generation profile %s", quiet)


_lock = threading.RLock()
_depth = 0
_restore = None


def arm(callback):
    # Register cleanup immediately after dispatch, before waiting for confirmation.
    global _restore
    _restore = callback


@contextmanager
def generation():
    global _depth, _restore
    entered = False
    try:
        with _lock:
            _depth += 1
            entered = True
            if _depth == 1:
                try:
                    begin(arm)
                except Exception as exc:
                    log.warning("Afterburner switch failed, continuing generation: %s", exc)
        yield
    finally:
        with _lock:
            if entered:
                _depth -= 1
            if entered and not _depth and _restore:
                restore, _restore = _restore, None
                try:
                    restore()
                except Exception as exc:
                    log.error("Check MSI Afterburner manually. Restore failed: %s", exc)


_wrapper = None
_active = False


def install():
    global _wrapper, _active
    from modules import processing

    if _active:
        return
    original = getattr(processing, "process_images_inner", None)
    if not callable(original):
        log.warning("Forge process_images_inner unavailable. Afterburner disabled.")
        return

    @wraps(original)
    def wrapped(*args, **kwargs):
        if not _active:
            return original(*args, **kwargs)
        with generation():
            return original(*args, **kwargs)

    _active = True
    _wrapper = wrapped
    processing.process_images_inner = wrapped


def unload():
    global _active
    from modules import processing

    _active = False
    if _wrapper is not None and processing.process_images_inner is _wrapper:
        processing.process_images_inner = _wrapper.__wrapped__


if sys.platform == "win32":
    script_callbacks.on_ui_settings(settings)
    script_callbacks.on_before_ui(install)
    script_callbacks.on_script_unloaded(unload)
