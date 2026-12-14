# Review of the Elloes fix pack (`fixpack/msi-claw-apply-fixes.sh`)

Reviewed at [Elloes/msi-claw-8-ex-ai-steamos-setup@3f7a93d](https://github.com/Elloes/msi-claw-8-ex-ai-steamos-setup/tree/3f7a93d). The script was read and statically checked (`bash -n`, `shellcheck`). `--check` was run on a non-Claw machine. It was **not** run in apply/revert mode, and nothing was tested on a Claw. The script is kept out of this repository for the reasons below. It remains in this repository's git history (commit "Import MSI Claw 8 EX AI+ port").

## Blocking problems

1. **The systemd units never run their scripts.** The system units use `%h/msi-claw-fix/...`. For system units `%h` is root's home (`/root`), but the scripts are written to the invoking user's `~/msi-claw-fix`. TDP sync, the resume re-sync and the volume-key service fail, yet the script reports them as installed. Pointing system units at a user-writable path would also let the user run code as root.
2. **`--revert` does not undo the install.** Revert mode runs without `sudo`, so deleting files in `/etc/systemd/system`, the firmware copy and the plugin folder fails, but "removed" is printed anyway. Running it with `sudo` instead sets `$HOME` to `/root` and misses everything in the user's home. On Bazzite the split-lock kernel argument is never removed. It also deletes `~/.config/MangoHud/MangoHud.conf` even if the file was there before the script ran.
3. **The plugin-install step cannot succeed.** It looks for the zip in `~/msi-claw-fix`, while the repo ships it in `fixpack/`. That zip was also packed with Windows `\` path separators, so `unzip` exits non-zero and the step reports failure.
4. **The DMC display-firmware pin cannot take effect on Bazzite.**
   - Fedora/Bazzite ships firmware as `.xz`, which the script's detection does not check for.
   - Its fallback copies the blob to `/var/lib/firmware`, which is not available when the display driver loads from the initramfs.
   - The pinned blob is DMC **v2.20**, which is older than the v2.36 shipped by current distributions. DMC manages display power states, not the VRR range, so the claimed VRR fix is unproven on this device.

## Other problems

- **The gamescope script does nothing.** It writes `gamescope.known_displays` without a `matches` function and calls `gamescope.set_dynamic_refresh_rates`, which does not exist. The 48-120 Hz claim is not implemented.
- **`--check` is not read-only.** It writes `~/msi-claw-fix/msi-claw-capabilities.txt`.
- **The DMI guard matches the wrong device.** It also matches the Lunar Lake "Claw 8 AI+". `MSI_CLAW_FORCE_DMI=1` is documented but never read.
- **The volume-key daemon cannot work.**
  - It blocks reading the first input device, so other devices are never watched.
  - It sends the key-up from a newly created virtual device on every key press, so the key is never released and devices are added and removed constantly.
- **Package installs are unsafe on Arch-based systems.** `pacman -Sy <pkg>` performs a partial upgrade, and failures are hidden.
- **The MangoHud config is overwritten without a backup.**
- **The TDP-sync script copies the MMIO PL1 to the MSR domain without any range check.** After a firmware reset, this can raise the user's limit.

## What still makes sense on Bazzite

The plugin already writes both RAPL domains itself, so the TDP-sync service is not needed. If you want split-lock mitigation off, Bazzite's supported route is:

```bash
rpm-ostree kargs --append-if-missing=split_lock_detect=off   # undo: --delete-if-present=split_lock_detect=off
```
