# Forge Neo Afterburner

Lower the GPU power limit during image generation in [Stable Diffusion WebUI Forge Neo](https://github.com/Haoming02/sd-webui-forge-classic/tree/neo) on Windows. Requires MSI Afterburner running in the same desktop session. SDK mode has been tested during generation on an RTX 4070 Ti with MACM 2.3. Restoration after Interrupt still needs verification.

**Off by default.** No pip dependencies, background service, scheduled tasks or elevation requests from the extension.

## Why use it?

Long batches can keep your GPU busy for hours. A temporary power limit lets you trade some generation speed for a cooler, quieter system without having to switch settings by hand.

> **Did you know?** As the GPU power limit approaches 100%, each extra watt can yield a smaller gain in generation speed. How much you gain depends on your GPU and workflow.

- **Heat during long runs.** If GPU temperatures climb as a batch progresses, lowering the power limit can reduce the heat your cooler has to dissipate.
- **Fan noise.** With less heat to remove, the fans may run at lower speeds. This can make overnight batches or working next to the PC more comfortable.
- **Power supply headroom.** Reducing sustained GPU power draw leaves more capacity for the CPU and other components.

If your GPU overheats or your PC shuts down under load, check the cooling system and power supply before continuing. A software limit cannot guarantee stability with an undersized or faulty PSU.

## Install

Clone into the Forge `extensions` directory and fully restart Forge.

```powershell
git clone https://github.com/ValentynTulub/forge-neo-afterburner.git
```

Open **Settings → MSI Afterburner**, select a mode and click **Apply settings**. Use a trusted local WebUI. These settings affect the host GPU for all workloads.

### Power limit (SDK)

This example shows **Power limit (SDK)** set to **50%**. The two CLI profile slots can stay unset in this mode.

![Forge Neo settings with Power limit (SDK) selected, the slider at 50% and both CLI slots unset](docs/images/afterburner-settings.png)

Choose a percentage supported by your card. For example, 70% of a 285 W reference limit is about 200 W. This is a ceiling, not a prediction of actual consumption.

- Reads the current Power Limit from Afterburner's MACM v2 control memory. If the current value is already at or below the target, it leaves it alone.
- Changes just the power field and asks Afterburner to apply the control settings. Linked controls such as temperature may follow Afterburner's own settings. Avoid editing or staging other changes during generation.
- Waits for readback. On exit, requests the original percentage only if the current value still matches the requested target. A manual change to a different percentage takes precedence.
- Requires writable MACM access. Afterburner may list multiple adapters, but **exactly one** must support power limit control and it must be the master GPU in Afterburner. If none or several qualify, or the master is different, generation continues without a change.
- The bridge checks the adapter count and entry size under the MACM lock before accessing the selected entry. It rejects invalid or changing layouts and out-of-range targets. No profile slots are needed.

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
