"""GPU efficiency mode on the MSI Claw 8 EX AI+ (Intel xe driver).

The xe driver offers a power profile per GPU engine group: "base" or
"power_saving", which prefers the GPU's efficient clock and ramps up slower.
Only gt0 (graphics) is touched; gt1 is the media engine. sysfs resets at boot,
so claw_features.apply_saved writes the saved choice again.
"""
import glob

import decky_plugin

POWER_PROFILE_GLOB = '/sys/class/drm/card[0-9]*/device/tile0/gt0/freq0/power_profile'
BASE = 'base'
POWER_SAVING = 'power_saving'


def _path():
  paths = sorted(glob.glob(POWER_PROFILE_GLOB))
  return paths[0] if paths else None


def _read():
  """(active, choices) from a line such as "[base] power_saving"."""
  path = _path()
  if not path:
    return None, []
  try:
    with open(path) as file:
      words = file.read().split()
  except OSError:
    return None, []
  active = next((word[1:-1] for word in words if word.startswith('[') and word.endswith(']')), None)
  return active, [word.strip('[]') for word in words]


def supports_efficiency_mode():
  choices = _read()[1]
  return BASE in choices and POWER_SAVING in choices


def efficiency_mode_enabled():
  return _read()[0] == POWER_SAVING


def set_efficiency_mode(enabled):
  """Returns True when the driver reports the requested mode afterwards."""
  if not supports_efficiency_mode():
    return False
  value = POWER_SAVING if enabled else BASE
  if _read()[0] == value:
    return True
  try:
    with open(_path(), 'w') as file:
      file.write(value)
  except OSError as e:
    decky_plugin.logger.error(f'{__name__} set_efficiency_mode({enabled}) {e}')
    return False
  return _read()[0] == value
