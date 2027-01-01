# Forge Neo Afterburner

Temporarily lower the GPU power limit, temperature target or both during image generation in [Stable Diffusion WebUI Forge Neo](https://github.com/Haoming02/sd-webui-forge-classic/tree/neo) on Windows. Requires MSI Afterburner running in the same desktop session.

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

### Power / Temp limits (SDK)

In Afterburner, **unlink Power Limit and Temp Limit** to control them independently. Keep your preferred priority setting. The extension writes neither the link nor the priority setting. In Forge, choose **Power / Temp limits (SDK)** and select the limits to change. No saved profiles are needed.

| Change Power Limit | Change Temp Limit | During generation |
| --- | --- | --- |
| Yes | No | Lower only the power limit (%) |
| No | Yes | Lower only the temperature target (°C) |
| Yes | Yes | Apply both limits in one SDK command |
| No | No | Skip SDK access |

For example, if your limits are 100% and 71°C, checking only **Change Temp Limit** and selecting 68°C leaves power at 100% and requests 71°C again when generation ends. The temperature setting is a target, not a guarantee of the measured GPU temperature.

Existing SDK configurations keep their power percentage and start with only **Change Power Limit** checked. The temperature slider starts at 70°C and has no effect until enabled.

- Each selected limit is only lowered. If it is already at or below the target, the extension leaves it alone. At the end, it restores each changed value only if it still matches the requested target. Manually changing one limit does not prevent restoration of the other.
- Temperature control requires MACM 2.1 or later. If Afterburner reports linked limits, the extension skips requests that include temperature. Power-only mode retains Afterburner's native linking behavior.
- For each selected control, exactly one adapter must support it and that adapter must be the Afterburner master. The extension checks the layout and supported ranges before writing. If one requested change fails validation, neither is sent. Check the Forge console for warnings.

<details>
<summary>Earlier power-only interface (before the two checkboxes)</summary>

![Previous Forge Neo settings with Power limit (SDK) at 50%](docs/images/afterburner-settings.png)

</details>

### Saved profiles (CLI)

For a custom fan curve or other saved settings, choose **two different, already configured slots** (1–5). The extension sends `-ProfileN` at the start and the configured return slot at the end. **This replaces unsaved settings and cannot detect your previous profile.** Check both slots manually first.

The CLI uses the standard path `C:\Program Files (x86)\MSI Afterburner\MSIAfterburner.exe` and checks for an existing MACM mapping. Command success does not prove the slot was applied. Support depends on the installed version and Windows permissions. If Windows reports error 740, the executable requires elevation. Leave Forge unelevated and try SDK mode. There is no automatic fallback between modes.

## Scope and first run

1. Note both limits and the priority in Afterburner. Keep Afterburner running.
2. Try a long enough txt2img batch to observe both sliders during generation and after it finishes. Repeat with img2img and **Interrupt**. Check the Forge console for warnings.
3. Switch to **Off** and apply settings to disable future changes. If a restore fails, reapply your normal settings manually.

The extension wraps Neo's [process_images_inner](https://github.com/Haoming02/sd-webui-forge-classic/blob/neo/modules/processing.py) in a Python context manager. Cleanup runs when that call returns or raises, including when an interrupt unwinds the call. Nested calls share a single change. Separate calls within a script may switch more than once. Model loading before this function, Extras and custom pipelines bypassing it are outside the scope.

If communication fails, generation continues. A pending command may still apply after a timeout. A forced process exit, driver reset, closing Afterburner, or another controller modifying the GPU can prevent restoration. Check Afterburner manually in those cases. Avoid running multiple Forge instances controlling the same GPU.

The original power-only mode was tested during generation on an RTX 4070 Ti with MACM 2.3. The new temperature and combined modes have mock coverage only. Run `python -m unittest discover -s tests` on Windows with Python 3.11+ to run the tests without accessing the GPU.

## Implementation references

- Forge Neo [extension loader](https://github.com/Haoming02/sd-webui-forge-classic/blob/neo/modules/scripts.py) and [callbacks](https://github.com/Haoming02/sd-webui-forge-classic/blob/neo/modules/script_callbacks.py)
- MSI Afterburner bundled SDK, `Include/MACMSharedMemory.h` and `Samples/SharedMemory/MACMSharedMemorySample`. The SDK files are not needed at runtime.
