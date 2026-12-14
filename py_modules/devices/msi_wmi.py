"""MSI WMI platform interfaces (kernel driver ``msi-wmi-platform``).

Semantics below come from the driver source carried by the Open Gaming
Collective kernel (tag v7.3.6-ogc4, drivers/platform/x86/msi-wmi-platform.c),
which Bazzite ships. On the Claw 8 EX AI+ (board MS-1T91) it exposes:

* firmware attributes ``ppt_pl1_spl`` (8-35) and ``ppt_pl2_sppt`` (9-45):
  integer watts written to the EC. Values outside min/max are rejected, there
  is no "default" value to go back to, and the EC is not guaranteed to keep
  them across suspend, so callers re-apply after resume.
* a platform-profile handler named ``msi-wmi-platform`` (EC shift mode). The
  ``custom`` choice is MSI's MANUAL mode used together with the PPT limits.
* hwmon ``msi_wmi_platform`` with two fans. ``pwmN_enable`` is a single EC flag
  shared by both fans: 1 = custom curve, 2 = firmware auto (writing 2 also
  restores the curve the driver saved at load). Curves have 6 points;
  temperatures are plain degrees C (not millidegrees) and pwm values are
  0-255, stored by the EC as percent.

Every function degrades to "unsupported" when the files are missing, so the
plugin keeps working on kernels without this driver.
"""
import glob
import os
import time

import decky_plugin

FW_ATTR_DIR = '/sys/class/firmware-attributes/msi-wmi-platform/attributes'
PL1_ATTR = 'ppt_pl1_spl'
PL2_ATTR = 'ppt_pl2_sppt'

PLATFORM_PROFILE_GLOB = '/sys/class/platform-profile/*'
PLATFORM_PROFILE_NAME = 'msi-wmi-platform'
CUSTOM_PROFILE = 'custom'

HWMON_GLOB = '/sys/class/hwmon/hwmon*'
HWMON_NAME = 'msi_wmi_platform'
FAN_CHANNELS = (1, 2)
FAN_POINTS = 6
PWM_ENABLE_CUSTOM = 1
PWM_ENABLE_AUTO = 2

# Pause between dependent EC writes, as Handheld Daemon does.
EC_WRITE_DELAY_S = 0.1


def _read(path):
  try:
    with open(path, 'r') as file:
      return file.read().strip()
  except Exception:
    return None


def _read_int(path):
  value = _read(path)
  try:
    return int(value)
  except (TypeError, ValueError):
    return None


def _write(path, value):
  try:
    with open(path, 'w') as file:
      file.write(str(value))
    return True
  except Exception as e:
    decky_plugin.logger.error(f'{__name__} write {path}={value}: {e}')
    return False


# ---------------------------------------------------------------------------
# Firmware TDP (PL1 / PL2)
# ---------------------------------------------------------------------------
def fw_attr_limits(name):
  """(min, max) declared by the firmware for an attribute, or None."""
  base = os.path.join(FW_ATTR_DIR, name)
  low = _read_int(os.path.join(base, 'min_value'))
  high = _read_int(os.path.join(base, 'max_value'))
  if low is None or high is None or low > high:
    return None
  return (low, high)


def fw_attr_value(name):
  return _read_int(os.path.join(FW_ATTR_DIR, name, 'current_value'))


def supports_fw_tdp():
  return fw_attr_limits(PL1_ATTR) is not None and fw_attr_limits(PL2_ATTR) is not None


def _clamp(value, limits):
  return max(limits[0], min(limits[1], int(value)))


def set_fw_tdp(pl1, pl2):
  """Write PL2 then PL1 (watts), clamped to the firmware ranges.

  PL2 is raised to at least PL1. Returns (pl1, pl2) as written, or None if a
  write failed or the interface is missing.
  """
  pl1_limits = fw_attr_limits(PL1_ATTR)
  pl2_limits = fw_attr_limits(PL2_ATTR)
  if not pl1_limits or not pl2_limits:
    return None

  pl1 = _clamp(pl1, pl1_limits)
  pl2 = _clamp(max(pl2, pl1), pl2_limits)

  if not _write(os.path.join(FW_ATTR_DIR, PL2_ATTR, 'current_value'), pl2):
    return None
  time.sleep(EC_WRITE_DELAY_S)
  if not _write(os.path.join(FW_ATTR_DIR, PL1_ATTR, 'current_value'), pl1):
    return None
  return (pl1, pl2)


# ---------------------------------------------------------------------------
# Platform profile (EC shift mode)
# ---------------------------------------------------------------------------
def platform_profile_dir():
  for directory in sorted(glob.glob(PLATFORM_PROFILE_GLOB)):
    if _read(os.path.join(directory, 'name')) == PLATFORM_PROFILE_NAME:
      return directory
  return None


def platform_profile_choices():
  directory = platform_profile_dir()
  choices = _read(os.path.join(directory, 'choices')) if directory else None
  return choices.split() if choices else []


def get_platform_profile():
  directory = platform_profile_dir()
  return _read(os.path.join(directory, 'profile')) if directory else None


def set_platform_profile(profile):
  directory = platform_profile_dir()
  if not directory or profile not in platform_profile_choices():
    return False
  if get_platform_profile() == profile:
    return True
  return _write(os.path.join(directory, 'profile'), profile)


# ---------------------------------------------------------------------------
# Fans
# ---------------------------------------------------------------------------
def fan_hwmon_dir():
  for directory in sorted(glob.glob(HWMON_GLOB)):
    if _read(os.path.join(directory, 'name')) == HWMON_NAME:
      return directory
  return None


def supports_fan_curve():
  directory = fan_hwmon_dir()
  if not directory:
    return False
  return all(
    os.path.exists(os.path.join(directory, f'pwm{channel}_auto_point{point}_{kind}'))
    for channel in FAN_CHANNELS
    for point in range(1, FAN_POINTS + 1)
    for kind in ('temp', 'pwm')
  ) and os.path.exists(os.path.join(directory, 'pwm1_enable'))


def fan_speeds_rpm():
  directory = fan_hwmon_dir()
  if not directory:
    return []
  return [_read_int(os.path.join(directory, f'fan{channel}_input')) for channel in FAN_CHANNELS]


def fan_mode_is_custom():
  directory = fan_hwmon_dir()
  return bool(directory) and _read_int(os.path.join(directory, 'pwm1_enable')) == PWM_ENABLE_CUSTOM


def read_fan_curve(channel=1):
  """[(temp_c, pwm), ...] for one fan, or None if unreadable."""
  directory = fan_hwmon_dir()
  if not directory:
    return None
  curve = []
  for point in range(1, FAN_POINTS + 1):
    temp = _read_int(os.path.join(directory, f'pwm{channel}_auto_point{point}_temp'))
    pwm = _read_int(os.path.join(directory, f'pwm{channel}_auto_point{point}_pwm'))
    if temp is None or pwm is None:
      return None
    curve.append((temp, pwm))
  return curve


def is_valid_curve(curve, min_temp=30, max_temp=100):
  """Sanity check: 6 points, temperatures strictly rising within range,
  pwm 0-255 and never falling as the temperature rises."""
  if not curve or len(curve) != FAN_POINTS:
    return False
  temps = [temp for temp, _ in curve]
  pwms = [pwm for _, pwm in curve]
  return (
    all(min_temp <= temp <= max_temp for temp in temps)
    and all(a < b for a, b in zip(temps, temps[1:]))
    and all(0 <= pwm <= 255 for pwm in pwms)
    and all(a <= b for a, b in zip(pwms, pwms[1:]))
  )


def set_fan_curves(curves):
  """Write {channel: curve} and switch the EC to custom mode.

  Every curve is validated first. Writing stops at the first failure and the
  fans are forced back to firmware control, so a half-written table is never
  left in charge.
  """
  directory = fan_hwmon_dir()
  if not directory or set(curves) != set(FAN_CHANNELS) \
      or not all(is_valid_curve(curve) for curve in curves.values()):
    return False
  for channel, curve in sorted(curves.items()):
    for point, (temp, pwm) in enumerate(curve, start=1):
      if not (_write(os.path.join(directory, f'pwm{channel}_auto_point{point}_temp'), temp)
              and _write(os.path.join(directory, f'pwm{channel}_auto_point{point}_pwm'), pwm)):
        set_fan_auto(force=True)
        return False
  return _write(os.path.join(directory, 'pwm1_enable'), PWM_ENABLE_CUSTOM)


def set_fan_auto(force=False):
  """Return both fans to firmware control (one shared EC flag). Writing 2 also
  makes the driver restore the curve tables it saved at load; force=True
  writes it even if auto mode is already reported."""
  directory = fan_hwmon_dir()
  if not directory:
    return False
  if not force and _read_int(os.path.join(directory, 'pwm1_enable')) == PWM_ENABLE_AUTO:
    return True
  return _write(os.path.join(directory, 'pwm1_enable'), PWM_ENABLE_AUTO)
