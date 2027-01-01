# SimpleDeckyTDP-MSI-Claw

[![CI](https://github.com/IOTech17/SimpleDeckyTDP-MSI-Claw/actions/workflows/ci.yml/badge.svg)](https://github.com/IOTech17/SimpleDeckyTDP-MSI-Claw/actions/workflows/ci.yml)

SimpleDeckyTDP-MSI-Claw is a Decky Loader plugin for the **MSI Claw 8 EX AI+** (model CG3EM: Intel Panther Lake "Arc G3 Extreme", 2 P + 8 E + 4 LP E-cores, Arc B390 iGPU, 80 Wh battery). It is [aarron-lee/SimpleDeckyTDP](https://github.com/aarron-lee/SimpleDeckyTDP) **v1.0.8** with the MSI Claw port from [Elloes/msi-claw-8-ex-ai-steamos-setup](https://github.com/Elloes/msi-claw-8-ex-ai-steamos-setup) merged on top. It keeps upstream's BSD 3-Clause license and is not affiliated with upstream or MSI.

Current version: **1.0.8+claw8ex.5**. The git history is upstream's history, so later upstream releases can be merged directly.

## What the port changes

Only the MSI Claw 8 EX AI+ is affected. On every other device the plugin behaves like upstream SimpleDeckyTDP.

| Area | Upstream SimpleDeckyTDP on Intel | This port on the Claw 8 EX AI+ |
|---|---|---|
| TDP slider | 3 W to firmware max (capped at 40 W) | **8-35 W**, read from MSI's firmware (`ppt_pl1_spl`) when the `msi-wmi-platform` driver is loaded; the backend clamps every write |
| Power limits | RAPL, one domain (MMIO, or MSR if MMIO is missing) | MSI **custom** shift mode + firmware PPT limits + **both** RAPL domains, ordered so PL1 never exceeds PL2 (see below) |
| Burst limit | - | Optional **PL2** above the TDP (9-45 W) for short loads; off means PL2 = TDP. Measured in one power-limited scene at 10 W + 2 W: a boost for about 14 s, then a drop below the normal rate, no gain on average |
| CPU boost | on/off toggle | **Off / Smart / Full**. Smart caps P / E / LP E-cores at 72 / 70 / 58 % of each class's max clock (3.4 / 2.5 / 1.8 GHz on the CG3EM) so the CPU leaves more of the power budget to the iGPU |
| Fans | - | **Auto / Quiet / Cool**. Presets derived from MSI's own curve: Quiet lowers the cool end and lets the fans stop when cool (as MSI's mode does) but keeps MSI's values for the two hottest points; Cool raises every point |
| Performance mode | - | MSI's Eco / Balanced / Comfort / Sport modes, offered only when "Enable TDP Controls" is off (the plugin needs "custom" for its own TDP) |
| Autotune | - | Optional. Finds the lowest TDP that keeps nearly the same frame rate in each game, with the TDP slider as the maximum (see below) |
| GPU efficiency mode | - | Optional. The Intel driver's `power_saving` profile: prefers the GPU's efficient clock. No saving was measured in the one game tested |
| VRR range | - | Optional, experimental **30-120 Hz** instead of the 48-120 Hz the screen announces (Bazzite; needs a restart) |
| Joystick lighting | - | On/off, effect, colour, speed, brightness (hid-msi driver) |
| Conflict warnings | - | The panel warns when another tool (Handheld Daemon, upstream SimpleDeckyTDP, Steam's TDP limit, ...) overrides the TDP, fans or mode |
| Default EPP | upstream default | `balance_power` |
| Battery charge limit | disabled | **50-100 %** in Advanced Options, shown only if the battery exposes a writable `charge_control_end_threshold` |
| Detection | - | DMI `board_name` `MS-1T91`, or `product_name` containing `Claw 8 EX AI`, `Claw 8 EX AI+` or `CG3EM` (logged at every start) |

The Claw controls (burst, fans, mode, lighting) are in the **MSI Claw** section below Power Control. Each control appears only if the kernel exposes it; the Bazzite / OGC kernels include both drivers.

Notes:

- **Why "custom" mode.** Measured on a retail unit under an all-core load: in MSI's own modes the embedded controller holds the power limit at the mode's value (25 W in Balanced), whatever is written to the firmware limits. In custom mode it lifts its ceiling, and the plugin's limits are enforced exactly (15.0 W and 30.0 W measured at 15 W and 30 W).
- **Autotune** compares a lower TDP with the slider's TDP back to back, about 10 seconds each, and keeps the lowest one that stays within 5 % (or 2 fps). Comparisons where the scene changed in between are thrown away. It then holds that TDP, checks it again every few minutes, sooner when the frame rate drops, and searches again after 15 to 30 minutes. A game that already uses all of its TDP keeps the slider's value. Results are saved per game and per TDP, except for launchers such as Heroic: Steam sees every game started from their window as the launcher. The frame rate comes from Steam's performance overlay (`mangoapp`), so it works in Game Mode only; the overlay can stay hidden. While a game runs it writes a temporary log, `~/mangoapp_*.csv`, and deletes it afterwards. With frame generation the rate includes generated frames. It changes the TDP only, never the CPU or GPU settings.
- **Autotune's target frame rate** is an optional setting per game (30 to 120 fps, shown while the game runs). Autotune then raises the TDP when the rate falls below the target, or 1 W early when the GPU is at its limit, and lowers it when there is power to spare, always between the minimum and the slider's TDP. If the target is out of reach it stays at the slider's TDP and says so. It does not add power for a single stuck frame (a load), nor while the chip leaves part of its TDP unused: then the CPU holds the game back. It does not cap the frame rate: set a cap in Steam or in the game too, not lower than the target. Generated frames count, so 60 real frames with 2x frame generation are 120. The custom burst limit is ignored while a target is set. Games started from a launcher's own window share one target.
- **VRR from 30 Hz** is experimental: it has not been tried on a real Claw yet. It installs a corrected screen description (EDID) in `/etc/firmware/edid` and sets two kernel arguments with `rpm-ostree`. It only does so for the exact factory EDID of the Claw's PN8007QB1-2 panel. 30 Hz is below the range MSI announces: if the screen flickers, turn it off and restart. If the screen stays black, pick the previous entry in the boot menu, which starts without it. Uninstalling the plugin also removes it: this starts two minutes later and takes a few minutes in the background, so wait about ten minutes before you restart.
- Smart boost appears only on an Intel CPU with exactly three core classes and needs CPU boost support. CPU controls appear with "Enable Manual CPU Controls" in Advanced Options.
- Use the `powersave` governor with Smart. Under `performance` the caps act as fixed clocks and the Energy Performance Preference (EPP) has no effect. Measured in one game (Severed Steel, 60 fps, battery): `performance` held 60 fps slightly better (99 % of the time, 96 % with `powersave` + `balance_power`) for about 0.5 W more.
- EPP `power` saved about 3.6 W of 22.7 W for the whole device while standing still in that game, but slowed it down in action (60 fps only 78-87 % of the time). Keep it for light games.
- If the firmware locks the MSR power limit, the plugin logs a single warning: TDP values above the locked limit then have no effect.
- Fan presets are derived from the firmware curve captured the first time (checked against the known MS-1T91 curve, so a leftover custom curve is never taken as MSI's). Uninstalling the plugin or choosing Auto returns the fans to the firmware.
- Lighting changes are saved to the controller's flash by the driver, so the plugin writes only what you change and waits until you stop moving a slider. Turning the lighting on also sends its colour, effect, speed and brightness, because after a reboot or sleep the driver's report can differ from what the controller shows. Steam has its own setting for these lights and applies it at every start; the plugin then puts the choice made in its panel back after 5 to 20 seconds. Until you change the lighting in the plugin, it leaves Steam's setting alone.
- After some sleeps started from Steam, the Claw can draw about 1 W more than normal (idle and load) until the next reboot, with sound or UI lag; the power limits then appear about 9 % high. Registers and limits are unchanged, so this is a platform resume issue, not the plugin. A reboot clears it.
- On first start, settings from an installed upstream SimpleDeckyTDP are imported once (never again, including after "Reset plugin settings").

### Not supported

- **Bypass charging**: no Linux interface. Use the charge limit instead.
- **ABXY lighting**: the driver exposes only the joystick rings.

## Install (Bazzite, SteamOS, CachyOS, ...)

Decky Loader must be installed. Do **not** run this plugin together with upstream SimpleDeckyTDP or another TDP tool (for example Handheld Daemon's TDP controls): they overwrite each other's limits.

From Desktop Mode or SSH, as your normal user (not root):

```bash
curl -L https://raw.githubusercontent.com/IOTech17/SimpleDeckyTDP-MSI-Claw/main/install.sh | bash
```

A specific version:

```bash
curl -L https://raw.githubusercontent.com/IOTech17/SimpleDeckyTDP-MSI-Claw/main/install.sh | VERSION=v1.0.8+claw8ex.5 bash
```

The script downloads the release zip, checks it, installs it to `~/homebrew/plugins/SimpleDeckyTDP-MSI-Claw` and restarts Decky. The plugin appears in Decky as **SimpleDeckyTDP-MSI-Claw**. Updates can also be installed from the plugin's System Info section, which follows this repository's releases.

### Check that the Claw was detected

```bash
cat /sys/class/dmi/id/product_name
journalctl -u plugin_loader -b | grep "msi_claw_8_ex_ai="
# or: grep -h "msi_claw_8_ex_ai=" ~/homebrew/logs/SimpleDeckyTDP-MSI-Claw/*.log
```

If the log says `msi_claw_8_ex_ai=False` on a Claw 8 EX AI+, please open an issue with the `product_name` output.

### Uninstall

Uninstall it in Decky: open Decky's settings, then **Plugins**, then the menu next to the plugin. This also hands the fans back to the firmware and removes the VRR change.

Deleting the folder by hand skips both. If you must, first set the fans to **Auto** and turn **VRR from 30 Hz** off in the panel, then:

```bash
sudo rm -rf ~/homebrew/plugins/SimpleDeckyTDP-MSI-Claw
sudo systemctl restart plugin_loader.service
```

## Troubleshooting

**Diagnostic report.** A read-only script (no root, no serial numbers or network addresses) prints everything needed for a bug report: firmware limits, RAPL, mode, fans, lighting, battery, services that may also control power, and the plugin log.

```bash
curl -L https://raw.githubusercontent.com/IOTech17/SimpleDeckyTDP-MSI-Claw/main/scripts/claw-diagnose.sh | bash
```

**TDP changes do nothing.** Check that the limits change when you move the slider, and that no other daemon is rewriting them:

```bash
cat /sys/class/powercap/intel-rapl-mmio:0/constraint_*_power_limit_uw
cat /sys/class/powercap/intel-rapl:0/constraint_*_power_limit_uw
```

On Bazzite, turn off TDP control in Handheld Daemon (if installed) and uninstall upstream SimpleDeckyTDP.

**Logs:** `journalctl -u plugin_loader -b | grep -i tdp`

## Development

You need Node.js, pnpm, jq and Python 3.

```bash
./scripts/build_i18n_json.sh
pnpm install
pnpm exec tsc --noEmit
pnpm run build
python3 -m unittest discover -s tests -v   # backend tests with simulated sysfs
```

Releases are built by `.github/workflows/release.yml` with the [Decky CLI](https://github.com/SteamDeckHomebrew/cli) when a `v*.*.*` tag is pushed. The release asset must be named `simpledeckytdp-msi-claw.zip`.

### Merging a new upstream release

A weekly workflow (`.github/workflows/upstream-sync.yml`) merges a new upstream release tag into an `upstream-sync/<tag>` branch, opens a pull request and starts CI on it. If the merge conflicts, or cannot be pushed, it opens an issue instead. Dependabot keeps the GitHub Actions and minor npm versions current; the Decky CLI used for releases is pinned in `release.yml`. By hand:

```bash
git remote add upstream https://github.com/aarron-lee/SimpleDeckyTDP.git
git fetch upstream --tags
git merge v1.0.9   # resolve conflicts, then run the checks above
```

## Credits

Autotune and the VRR fix are adapted from [ClawDeck](https://github.com/IHulkSmashI/ClawDeck), from its last MIT-licensed version. The EDID data comes from [Zendo-GIT's Intel VRR Range Fix](https://github.com/Zendo-GIT/Intel-Handheld-and-ARC-GPU-laboratory) (MIT). License texts: [py_modules/THIRD_PARTY_NOTICES.md](py_modules/THIRD_PARTY_NOTICES.md).

## About the Elloes "fix pack"

The Elloes repository also ships `fixpack/msi-claw-apply-fixes.sh`, a system-level script (firmware pin, systemd units, gamescope config). It is **not** included here. A review found that, among other things, its systemd units point at `/root/...` and never run, `--revert` does not remove what it installed, its plugin-install step cannot succeed, and its display-firmware pin cannot take effect on Bazzite. Details are in [docs/fixpack-review.md](docs/fixpack-review.md). The plugin does not need it.

---

The rest of this file is upstream's README. Its install, update and uninstall commands are for the upstream plugin: do not use them for this one.

# SimpleDeckyTDP

[![](https://img.shields.io/github/downloads/aarron-lee/SimpleDeckyTDP/total.svg)](https://github.com/aarron-lee/SimpleDeckyTDP/releases)

This is a Linux TDP Decky Plugin with support for AMD and experimental Intel support

- [Features](#features)
- [Compatibility](#compatibility)
- [Requirements](#requirements)
- [Installation](#install)
  - [Prerequisites](#prerequisites)
  - [Quick Install / Update](#quick-install--update)
  - [SteamOS Installation](#steamos-installation)
  - [Manual Install](#manual-install)
- [Manual Build](#manual-build)
- [Uninstall Instructions](#uninstall-instructions)
- [Advanced Configuration](#advanced-configuration)
  - [Desktop App](#desktop-app)
  - [Custom Device Settings](#custom-device-settings)
  - [CPU Boost Controls](#are-there-cpu-boost-controls)
- [Troubleshooting](#troubleshooting)
  - [Steam Deck Troubleshooting](#steam-deck-troubleshooting)
  - [ROG Ally Troubleshooting](#rog-ally-troubleshooting)
  - [Ryzenadj Troubleshooting](#ryzenadj-troubleshooting)
- [Attribution](#attribution)

![plugin image](./img/recent.jpg)

## Features

- per game TDP Profiles (and optional separate AC Power Profiles)
  - custom TDP limits
- Power Governor and Energy Performance Preference controls
- GPU Controls
  - GPU Controls are not available on Intel
- SMT control
- CPU Boost control\*
  - note, AMD devices require a newer kernel for CPU boost controls
  - CPU boost controls appear automatically if it's available
- set TDP on AC Power events and suspend-resume events
- TDP Polling - useful for devices that change TDP in the background
- Desktop App - see [Desktop App Section](#desktop-app) for more details
- Legion Go TDP via WMI calls (allows for TDP control with secure boot)
- ROG Ally TDP via WMI calls (allows for TDP control with secure boot)
- (For ROG Ally) Battery Charge Limit
- etc

## Compatibility

Tested on SteamOS, ChimeraOS, NobaraOS, SteamFork, and Bazzite.

Other distros not tested. Intel support is experimental and still a work in progress.

Currently NOT compatible with Nvidia or other discrete GPU systems, this plugin is currently for APUs only

## Requirements

### AMD

This plugin builds + ships ryzenadj for TDP control, but will prioritize any pre-installed ryzenadj binary that can be located in your PATH. ChimeraOS, Bazzite Deck Edition, and NobaraOS Deck edition, should already have ryzenadj pre-installed.

Certain devices, such as the Steam Deck, Legion Go + S, ROG Ally, and Ally X, do not need ryzenadj for TDP control.

### Intel (experimental)

Intel support was built for the `intel_pstate` scaling driver, and is still an experimental work in progress.

To check if your system is compatible, run the following in terminal:

```bash
cat /sys/devices/system/cpu/cpufreq/policy*/scaling_driver
```

If the scaling is `intel_pstate`, then your device should be compatible

# Install

### Prerequisites

Decky Loader must already be installed.

### Quick Install / Update

Run the following in terminal, then reboot. Note that this works both for installing or updating the plugin

```
curl -L https://github.com/aarron-lee/SimpleDeckyTDP/raw/main/install.sh | sh
```

### Install An Older Version

Run the following in terminal, then reboot. Make sure to change the version number


```bash
# example: install v1.0.0
curl -L https://github.com/aarron-lee/SimpleDeckyTDP/raw/main/install.sh | VERSION=v1.0.0 sh
```

### Manual Install

Download the latest release from the [releases page](https://github.com/aarron-lee/SimpleDeckyTDP/releases)

Unzip the zip file, and move the `SimpleDeckyTDP` folder to your `$HOME/homebrew/plugins` directory

then run:

```
sudo systemctl restart plugin_loader.service
```

## Manual build

Dependencies:

- Node.js v16.14+ and pnpm installed
- fully functional ryzenadj

```bash
git clone https://github.com/aarron-lee/SimpleDeckyTDP.git

cd SimpleDeckyTDP

# if pnpm not already installed
npm install -g pnpm

pnpm install
pnpm update @decky/ui --latest
pnpm run build
```

Afterwards, you can place the entire `SimpleDeckyTDP` folder in the `~/homebrew/plugins` directly, then restart your plugin service

```bash
sudo systemctl restart plugin_loader.service
```

### Uninstall Instructions

In Desktop mode, run the following in terminal:

```bash
sudo rm -rf $HOME/homebrew/plugins/SimpleDeckyTDP
sudo systemctl restart plugin_loader.service
```

## Advanced configuration

### Desktop App

(Experimental) [SimpleDeckyTDP-Desktop App](https://github.com/aarron-lee/SimpleDeckyTDP-Desktop) - Desktop port of SimpleDeckyTDP

Intel support is still a work in progress for the Desktop app

- Note: the Desktop app does not have full feature parity with the Decky Plugin. Certain features cannot be implemented yet, such as:
  - per-game profiles
  - AC Profiles (in the Desktop app, AC Profiles are only supported on select devices)
  - etc

The Desktop App also should not be used simultaneously with the SimpleDeckyTDP decky plugin, you should only use one or the other at any given time.

This is because 2-way communication between the plugin and Desktop app is currently not possible.

### Are there CPU boost controls?

Note, CPU Boost should generally be disabled for the ROG Ally and Ally X, CPU boost is known to cause excessive power draw on the Ally and Ally X

CPU Boost controls require a scaling-driver that supports CPU boost. Many distros, by default, use `amd-pstate-epp` as the scaling driver. You must be on a newer kernel for to get CPU Boost controls on `amd-pstate-epp`

CPU boost controls will appear automatically if they're available

If you previously changed to amd_pstate=passive for to get CPU boost controls on BazziteOS, you can revert it via the following:

```
rpm-ostree kargs --delete-if-present=amd_pstate=passive
```

## Troubleshooting

### TDP Control is not working

First try updating the plugin to the latest version.

```
# update script
curl -L https://github.com/aarron-lee/SimpleDeckyTDP/raw/main/install.sh | sh
```

If this doesn't fix your issue, next try deleting your `$HOME/homebrew/settings/SimpleDeckyTDP/settings.json` file, and rebooting.

If neither works, please create a github issue.

### Buggy behavior after upgrading the plugin to a new version

If you see buggy behavior after upgrading to a new version of the plugin, it might be due to some bad values in an older settings file.

Try deleting the `$HOME/homebrew/settings/SimpleDeckyTDP/settings.json` file.

Note that this will delete any of your saved TDP profiles, so you could optionally copy it somewhere else to keep it as a backup instead.

### My eGPU is being affected by TDP settings

The Steam GPU slider reportedly affects eGPUs, if you are using an eGPU you should disable Steam's GPU toggle.

### Steam Deck troubleshooting

Valve changed the scaling driver from `acpi-cpufreq` to `amd-pstate-epp` in SteamOS version 3.7.5.

This change reportedly causes issues with EPP and CPU boost controls if you already had SDTDP installed. The solution is to fully reset the SDTDP settings via deleting the settings file.

NOTE: this will reset any per-game profiles you have previously made.

```bash
# run this to remove the old settings.json
rm $HOME/homebrew/settings/SimpleDeckyTDP/settings.json
```

### ROG Ally Troubleshooting

The ROG ally has some known issues related to CPU Boost and SMT.

- Suspend often gets borked if you disable SMT
  - SDTDP ships a workaround for the SMT bug on the Ally and Ally X, where it will temporarily turn on SMT before suspend
- CPU boost is reportedly misconfigured on the Ally and causes excessive power usage, disabling CPU boost is recommended

#### Rog Ally Extreme Power Save (aka MCU Powersave)

After enabling Extreme Powersave mode (aka MCU powersave), make sure you're on the latest MCU firmware (319 if original ROG Ally, 314 for the Ally X).

If you encounter issues with suspend, or back buttons not working after suspend-resume, it is likely due to your MCU firmware not being up to date, or your distro shipping old Asus-linux kernel modules.

### Legion Go Troubleshooting

The Legion Go requires using Lenovo's built-in WMI methods for device stability.

This use the Legion Go driver that adds TDP controls in the kernel.

This should also work for the Legion Go S.

### Ryzenadj troubleshooting

Note, SimpleDeckyTDP now ships it's own bundled ryzenadj, but by default the plugin will try to use ryzenadj that is already on the system. if `which ryzenadj` in terminal outputs a value, that will be used by the plugin.

The bundled ryzenadj can be found at `$HOME/homebrew/plugins/SimpleDeckyTDP/bin/ryzenadj`

To test your ryzenadj, try the following:

```
$ sudo ryzenadj -a 14000 -b 14000 -c 14000
```

the command above sets 14W TDP. You should see the following if sucessful:

```
Sucessfully set stapm_limit to 14000
Sucessfully set fast_limit to 14000
Sucessfully set slow_limit to 14000
```

If you don't see the success messages, your ryzenadj is most likely not working or configured for your device.

You can also test by running the following:

```
$ sudo ryzenadj -i
```

This should print out a table that looks something like the following:

```
CPU Family: Rembrandt
SMU BIOS Interface Version: 18
Version: v0.13.0
PM Table Version: 450005
|        Name         |   Value   |     Parameter      |
|---------------------|-----------|--------------------|
| STAPM LIMIT         |     8.000 | stapm-limit        |
| STAPM VALUE         |     0.062 |                    |
```

If you see an error, you may need to set `iomem=relaxed` as a boot parameter for your kernel, or disable secure boot.

Note that if you have SELinux + early lockdown enabled, ryzenadj will not work when trying to set TDP.

For Bazzite users, you can enable `iomem=relaxed` via running the following:

```bash
# for Bazzite users
rpm-ostree kargs --append-if-missing=iomem=relaxed
```

If you later want to remove the karg, run:

```bash
# for Bazzite users
rpm-ostree kargs --delete-if-present="iomem=relaxed"
```

# Attribution

Thanks to the following for making this plugin possible:

- [PowerControl](https://github.com/mengmeet/PowerControl/)
- [hhd-adjustor](https://github.com/hhd-dev/adjustor/)
- [hhd-hwinfo](https://github.com/hhd-dev/hwinfo)
- [decky loader](https://github.com/SteamDeckHomebrew/decky-loader/)
- [ryzenadj](https://github.com/FlyGoat/RyzenAdj)

As well as a big shoutout to SteamFork folks for troubleshooting and testing Intel support
