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
# Keep the stored radio value so existing Forge configurations continue to work.
OFF, SDK, PROFILES = "Off", "Power limit (SDK)", "Saved profiles (CLI)"
SLOTS = ["Unset", "1", "2", "3", "4", "5"]
SECTION = ("neo_afterburner", "MSI Afterburner")


def settings():
    def add(key, default, label, component, **args):
        shared.opts.add_option("neo_ab_" + key, shared.OptionInfo(
            default, label, component, args, section=SECTION, restrict_api=True))

    add("mode", OFF, "During generation", gr.Radio,
        choices=[(OFF, OFF), ("Power / Temp limits (SDK)", SDK), (PROFILES, PROFILES)],
        info="SDK only lowers checked limits and restores them after generation.")
    add("power_enabled", True, "SDK • Change Power Limit", gr.Checkbox)
    add("limit", 70, "Power Limit (%)", gr.Slider, minimum=1, maximum=100, step=1)
    add("temp_enabled", False, "SDK • Change Temp Limit", gr.Checkbox,
        info="Unlink the limits in Afterburner first. Your priority setting stays unchanged.")
    add("temp_limit", 70, "Temp Limit (°C)", gr.Slider, minimum=1, maximum=100, step=1,
        info="Use a target supported by your GPU. Leave both boxes unchecked to skip changes.")
    add("quiet", "Unset", "CLI • Generation profile", gr.Dropdown, choices=SLOTS)
    add("restore", "Unset", "CLI • Return profile", gr.Dropdown, choices=SLOTS,
        info="Uses a fixed saved slot. Unsaved adjustments will be lost.")


def begin(arm):
    opts = shared.opts
    mode = getattr(opts, "neo_ab_mode", OFF)
    if mode == SDK:
        targets = {}
        if getattr(opts, "neo_ab_power_enabled", True):
            targets["power"] = int(opts.neo_ab_limit)
        if getattr(opts, "neo_ab_temp_enabled", False):
            targets["temperature"] = int(opts.neo_ab_temp_limit)
        if any(not 1 <= value <= 100 for value in targets.values()):
            raise ValueError("Invalid SDK limit")
        bridge.lower_limits(targets, arm)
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
