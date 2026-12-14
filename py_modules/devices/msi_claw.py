"""MSI Claw 8 EX AI+ (Panther Lake / Arc B390 "Xe3", model CG3EM) support.

This module is the MSI counterpart of the per-vendor modules in this package
(``rog_ally.py``, ``lenovo.py``, ``steam_deck.py``). It holds what is genuinely
device specific for the Claw 8 EX AI+. Anything MSI does not expose to Linux is
implemented as an explicit, documented placeholder instead of a guess that
silently fails.

WHAT IS IMPLEMENTED HERE
* Battery reporting: percentage, status, energy_now/full, power draw and cycle
  count from ``/sys/class/power_supply``. The Claw has an 80 Wh 4-cell
  Li-polymer pack; nothing in the reporting is size dependent.
* A capability summary for logs and bug reports. Fan curves, the platform
  profile and firmware power limits live in ``msi_wmi.py`` (msi-wmi-platform
  driver), the joystick lighting in ``msi_rgb.py`` (hid-msi driver), and the
  features built on them in ``claw_features.py``.

WHAT IS NOT IMPLEMENTED, AND WHY
* BYPASS CHARGING. MSI Center's bypass mode runs from AC without charging the
  pack. There is no generic Linux attribute for it. Some MSI laptops expose it
  through ACPI-WMI, but the Claw's WMI GUIDs are not confirmed, so
  ``supports_bypass_charging()`` returns False and the README documents it.
  Charge *limits* are handled in ``charge_limit.py`` via the power supply class.
* MSI CENTER INTEGRATION. MSI Center / MSI Center M are Windows applications;
  there is no Linux service to call. Everything the plugin needs from MSI Center
  is either a sysfs/EC value (handled above) or unavailable. The plugin replaces
  "ask MSI Center" calls with direct sysfs access and documents the gaps.
  ``get_msi_center_status()`` reports what was found for the UI and bug reports.
"""

import glob
import os

import decky_plugin
from devices import msi_rgb, msi_wmi

# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------
MSI_VENDOR = "Micro-Star International"      # /sys/class/dmi/id/sys_vendor
MSI_PRODUCT_SUBSTRINGS = [
  "Claw 8 EX AI+",
  "Claw 8 EX AI",
  "CG3EM",
]
MSI_MODEL = "CG3EM"

# 80 Wh 4-cell Li-polymer. Used for runtime estimates only; the kernel reports
# the real values, so a different pack revision still reports correctly.
BATTERY_WH = 80.0
BATTERY_CELLS = 4

# ---------------------------------------------------------------------------
# Fan / RGB (implemented in msi_wmi.py / msi_rgb.py)
# ---------------------------------------------------------------------------
def supports_fan_control():
  return msi_wmi.supports_fan_curve()

def supports_rgb_control():
  return msi_rgb.get_state() is not None

# ---------------------------------------------------------------------------
# Charging
# ---------------------------------------------------------------------------
def supports_bypass_charging():
  """Always False until an MSI Claw ACPI-WMI bypass interface is confirmed.

  MSI Center's bypass mode has no generic Linux attribute. Do not invent one:
  writing an unknown EC/WMI call can leave the pack in an undefined state.
  See the module docstring and the README "Known limitations" section.
  """
  return False

def bypass_charging_status():
  """Placeholder for the bypass-charging state. See supports_bypass_charging()."""
  return None

# ---------------------------------------------------------------------------
# Battery reporting (80 Wh 4-cell Li-polymer)
# ---------------------------------------------------------------------------
def battery_path():
  """Return the battery's power_supply directory, or None."""
  for candidate in ('/sys/class/power_supply/BAT1', '/sys/class/power_supply/BAT0'):
    if os.path.isdir(candidate):
      return candidate
  for path in glob.glob('/sys/class/power_supply/BAT*'):
    return path
  return None

def _read_int(path):
  try:
    with open(path, 'r') as file:
      return int(file.read().strip())
  except Exception:
    return None

def _read_str(path):
  try:
    with open(path, 'r') as file:
      return file.read().strip()
  except Exception:
    return None

def get_battery_info():
  """Battery percentage and health data for the UI / bug reports.

  ``energy_now`` and ``energy_full`` are in microwatt-hours on this platform and
  ``capacity`` is the percentage the firmware reports. ``cycle_count`` is
  present on most MSI packs; when absent it is returned as None.
  """
  path = battery_path()
  if not path:
    return None

  energy_now = _read_int(os.path.join(path, 'energy_now'))
  energy_full = _read_int(os.path.join(path, 'energy_full'))
  energy_full_design = _read_int(os.path.join(path, 'energy_full_design'))
  power_now = _read_int(os.path.join(path, 'power_now'))

  info = {
    'path': path,
    'capacity': _read_int(os.path.join(path, 'capacity')),
    'status': _read_str(os.path.join(path, 'status')),
    'energy_now_wh': round(energy_now / 1_000_000, 2) if energy_now else None,
    'energy_full_wh': round(energy_full / 1_000_000, 2) if energy_full else None,
    'energy_full_design_wh': round(energy_full_design / 1_000_000, 2) if energy_full_design else None,
    'power_now_w': round(power_now / 1_000_000, 2) if power_now else None,
    'cycle_count': _read_int(os.path.join(path, 'cycle_count')),
    'pack_wh_nominal': BATTERY_WH,
    'pack_cells': BATTERY_CELLS,
  }

  if energy_full and energy_full_design:
    info['health_percent'] = round(100.0 * energy_full / energy_full_design, 1)

  return info

# ---------------------------------------------------------------------------
# MSI Center replacement summary
# ---------------------------------------------------------------------------
def get_msi_center_status():
  """Report which MSI Center features have a Linux equivalent.

  MSI Center / MSI Center M are Windows-only. This dict tells the UI (and bug
  reports) what the plugin can do directly and what still needs MSI Center on a
  Windows install. Unknown is reported as False on purpose.
  """
  return {
    'msiCenterAvailable': False,          # no Linux service to call
    'fanControlAvailable': supports_fan_control(),
    'rgbControlAvailable': supports_rgb_control(),
    'chargeLimitAvailable': _charge_limit_available(),
    'bypassChargingAvailable': supports_bypass_charging(),
    'batteryReportingAvailable': battery_path() is not None,
    'tdpControlAvailable': os.path.exists(
      '/sys/devices/virtual/powercap/intel-rapl-mmio/intel-rapl-mmio:0/constraint_0_power_limit_uw'
    ),
    'workaround': (
      'Bypass charging needs MSI Center on Windows; TDP, EPP, fans, performance '
      'mode, joystick lighting, charge limit and battery reporting are handled '
      'by this plugin through sysfs.'
    ),
  }

def _charge_limit_available():
  # Imported lazily to avoid a circular import (charge_limit imports devices).
  try:
    import charge_limit
    return charge_limit.supports_charge_limit()
  except Exception:
    return False

def init():
  """Log the detected MSI capabilities once at plugin start."""
  try:
    status = get_msi_center_status()
    battery = get_battery_info()
    decky_plugin.logger.info(f'{__name__} MSI Claw 8 EX AI+ capabilities: {status}')
    if battery:
      decky_plugin.logger.info(f'{__name__} battery: {battery}')
  except Exception as e:
    decky_plugin.logger.error(f'{__name__} init {e}')

