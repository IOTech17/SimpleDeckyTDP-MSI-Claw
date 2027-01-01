"""GPU efficiency mode on the MSI Claw 8 EX AI+ (Intel xe driver).

The xe driver offers a power profile per GPU engine group: "base" or
"power_saving", which prefers the GPU's efficient clock and ramps up slower.
Only gt0 (graphics) is touched; gt1 is the media engine. sysfs resets at boot,
so claw_features.apply_saved writes the saved choice again.

LoadReader tells Autotune whether the GPU has power to spare, PowerReader how much
the chip uses.
"""
import glob
import os
import time

import decky_plugin

GT_GLOB = '/sys/class/drm/card[0-9]*/device/tile0/gt0'
# With power to spare the GPU boosts to its top clock and can touch the power limit
# there. Short of power it is held well below: about 1000 of 2300 MHz in a game.
SLOW_SHARE = 0.7
ENERGY_PATH = '/sys/devices/virtual/powercap/intel-rapl/intel-rapl:0/energy_uj'
MIN_WATTS = 2  # the running chip never uses less: the counter stands still
POWER_PROFILE_GLOB = f'{GT_GLOB}/freq0/power_profile'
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


class LoadReader:
  """How busy the GPU was since the last read, and whether the power limit holds
  it at a low clock."""

  def __init__(self):
    paths = sorted(glob.glob(GT_GLOB))
    self._gt = paths[0] if paths else None
    self._last = None  # (time, idle time), both in ms
    self.flagged = False  # a power limit acted at the last read, at any clock

  def _text(self, name):
    try:
      with open(os.path.join(self._gt, name)) as file:
        return file.read().strip()
    except OSError:
      return ''

  def read(self):
    """(busy in %, limited), each None when unknown."""
    if not self._gt:
      return None, None
    now = time.monotonic() * 1000
    idle = self._text('gtidle/idle_residency_ms')
    before, self._last = self._last, (now, int(idle)) if idle.isdigit() else None
    busy = None
    if before and self._last and now > before[0] and self._last[1] >= before[1]:
      busy = max(0.0, 100 * (1 - (self._last[1] - before[1]) / (now - before[0])))
    reasons = self._text('freq0/throttle/reasons')
    # Both power limits: which one acts depends on the burst limit.
    self.flagged = 'pl1' in reasons or 'pl2' in reasons
    clock, top = self._text('freq0/act_freq'), self._text('freq0/rp0_freq')
    if not reasons or not clock.isdigit() or not top.isdigit():
      return busy, None
    if self.flagged and not 0 < int(clock) < SLOW_SHARE * int(top):
      return busy, None  # boosting into the limit, or asleep: says nothing
    return busy, self.flagged


class PowerReader:
  """Mean package power in watts since the last read."""

  def __init__(self):
    self._last = None  # (time in s, energy in uJ)

  def read(self):
    try:
      with open(ENERGY_PATH) as file:
        now = (time.monotonic(), int(file.read()))
    except (OSError, ValueError):
      self._last = None
      return None
    before, self._last = self._last, now
    if not before or now[0] <= before[0]:
      return None
    watts = (now[1] - before[1]) / (now[0] - before[0]) / 1e6  # negative when the counter wrapped
    return watts if watts >= MIN_WATTS else None
