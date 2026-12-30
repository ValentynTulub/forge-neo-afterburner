# Forge Neo Afterburner

Lower the GPU power limit during image generation in [Stable Diffusion WebUI Forge Neo](https://github.com/Haoming02/sd-webui-forge-classic/tree/neo) on Windows. Requires MSI Afterburner running in the same desktop session. Experimental, awaiting hardware testing.

**Off by default.** No pip dependencies, background service, scheduled tasks or elevation requests from the extension.

## Install

Clone into the Forge `extensions` directory and fully restart Forge.

```powershell
git clone https://github.com/ValentynTulub/forge-neo-afterburner.git
```

Open **Settings → MSI Afterburner**, select a mode and click **Apply settings**. Use a trusted local WebUI. These settings affect the host GPU for all workloads.

### Power limit (SDK)

Start here for a single GPU. Choose a percentage supported by your card. For example, 70% of a 285 W reference limit is about 200 W. This is a ceiling, not a prediction of actual consumption.

- Reads the current Power Limit from Afterburner's MACM v2 control memory. If the current value is already at or below the target, it leaves it alone.
- Changes just the power field and asks Afterburner to apply the control settings. Linked controls such as temperature may follow Afterburner's own settings. Avoid editing or staging other changes during generation.
- Waits for readback. On exit, requests the original percentage only if the current value still matches the requested target. A manual change to a different percentage takes precedence.
- Requires one GPU entry, writable MACM access and power limit support. An out-of-range target is skipped. No profile slots are needed.

### Saved profiles (CLI)

For a custom fan curve or other saved settings, choose **two different, already configured slots** (1–5). The extension sends `-ProfileN` at the start and the configured return slot at the end. **This replaces unsaved settings and cannot detect your previous profile.** Check both slots manually first.

The CLI uses the standard path `C:\Program Files (x86)\MSI Afterburner\MSIAfterburner.exe` and checks for an existing MACM mapping. Command success does not prove the slot was applied. Support depends on the installed version and Windows permissions. If Windows reports error 740, the executable requires elevation. Leave Forge unelevated and try SDK mode. There is no automatic fallback between modes.

## Scope and first run

1. Note your original Power Limit in Afterburner. Keep Afterburner running.
2. Try a long enough txt2img batch to observe the slider during generation and after it finishes. Repeat with img2img and **Interrupt**. Check the Forge console for warnings.
3. Switch to **Off** and apply settings to disable future changes. If a restore fails, reapply your normal settings manually.

The extension wraps Neo's [process_images_inner](https://github.com/Haoming02/sd-webui-forge-classic/blob/neo/modules/processing.py) in a Python context manager. Cleanup runs when that call returns or raises, including when an interrupt unwinds the call. Nested calls share a single change. Separate calls within a script may switch more than once. Model loading before this function, Extras and custom pipelines bypassing it are outside the scope.

If communication fails, generation continues. A pending command may still apply after a timeout. A forced process exit, driver reset, closing Afterburner, or another controller modifying the GPU can prevent restoration. Check Afterburner manually in those cases. Avoid running multiple Forge instances controlling the same GPU.

## Implementation references

- Forge Neo [extension loader](https://github.com/Haoming02/sd-webui-forge-classic/blob/neo/modules/scripts.py) and [callbacks](https://github.com/Haoming02/sd-webui-forge-classic/blob/neo/modules/script_callbacks.py)
- MSI Afterburner bundled SDK, `Include/MACMSharedMemory.h` and `Samples/SharedMemory/MACMSharedMemorySample`. The SDK files are not needed at runtime.
