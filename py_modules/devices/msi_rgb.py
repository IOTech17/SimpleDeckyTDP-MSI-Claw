"""Joystick ring lighting of the MSI Claw controller (kernel driver ``hid-msi``).

Semantics from the Open Gaming Collective kernel (v7.3.6-ogc4,
drivers/hid/hid-msi.c). The LED is a multicolor LED class device named
``go:rgb:joystick_rings`` with:

* ``enabled``: boolean; false shows black.
* ``effect``: one of the names listed in ``effect_index``.
* ``speed``: 0-20 (20 = fastest), range in ``speed_range``.
* ``brightness``: 0-``max_brightness`` (100).
* ``multi_intensity``: "R G B"; the LED core clamps each channel to
  max_brightness (100). Used by the monocolor and breathe effects.

Every change is written to the controller MCU *and synced to its flash*, so the
settings survive reboots and other operating systems. To avoid needless flash
writes this module only writes attributes whose value actually changes, and
the plugin never writes lighting at startup or resume.
"""
import glob
import os

import decky_plugin

LED_GLOB = '/sys/class/leds/*:rgb:joystick_rings'


def _read(path):
  try:
    with open(path, 'r') as file:
      return file.read().strip()
  except Exception:
    return None


def _write(path, value):
  try:
    with open(path, 'w') as file:
      file.write(str(value))
    return True
  except Exception as e:
    decky_plugin.logger.error(f'{__name__} write {path}={value}: {e}')
    return False


def led_dir():
  for directory in sorted(glob.glob(LED_GLOB)):
    if os.path.exists(os.path.join(directory, 'effect')):
      return directory
  return None


def supports_rgb():
  return led_dir() is not None


def _int_or(value, default):
  try:
    return int(value)
  except (TypeError, ValueError):
    return default


def get_state():
  """Current lighting state as reported by the driver, or None."""
  directory = led_dir()
  if not directory:
    return None
  speed_range = (_read(os.path.join(directory, 'speed_range')) or '0-20').split('-')
  intensity = (_read(os.path.join(directory, 'multi_intensity')) or '').split()
  return {
    'enabled': _read(os.path.join(directory, 'enabled')) in ('true', '1', 'Y', 'y'),
    'effect': _read(os.path.join(directory, 'effect')),
    'effects': (_read(os.path.join(directory, 'effect_index')) or '').split(),
    'speed': _int_or(_read(os.path.join(directory, 'speed')), 0),
    'speedMin': _int_or(speed_range[0], 0),
    'speedMax': _int_or(speed_range[-1], 20),
    'brightness': _int_or(_read(os.path.join(directory, 'brightness')), 0),
    'maxBrightness': _int_or(_read(os.path.join(directory, 'max_brightness')), 100),
    'color': [_int_or(channel, 0) for channel in intensity[:3]] if len(intensity) >= 3 else [0, 0, 0],
  }


def set_state(new_state):
  """Apply the given fields (any subset of get_state()'s keys). Every field
  given is written, even if the driver reports the same value: after a boot
  the driver does not read the controller back, so its report can differ
  from what the controller shows. Turning the lighting on also sends the
  effect, colour, speed and brightness the driver reports, so the
  controller shows what the plugin displays. Returns the new state, or None
  if the LED is missing or a value is invalid (nothing is written then)."""
  directory = led_dir()
  current = get_state()
  if not directory or current is None:
    return None

  if new_state.get('enabled') is True:
    new_state = {'effect': current['effect'], 'color': current['color'],
                 'speed': current['speed'], 'brightness': current['brightness'], **new_state}

  writes = []

  if 'effect' in new_state:
    if new_state['effect'] not in current['effects']:
      return None
    writes.append(('effect', new_state['effect']))

  if 'speed' in new_state:
    speed = _int_or(new_state['speed'], None)
    if speed is None or not current['speedMin'] <= speed <= current['speedMax']:
      return None
    writes.append(('speed', speed))

  if 'color' in new_state:
    color = new_state['color']
    if (not isinstance(color, (list, tuple)) or len(color) != 3
        or any(_int_or(channel, -1) < 0 or _int_or(channel, -1) > current['maxBrightness'] for channel in color)):
      return None
    writes.append(('multi_intensity', ' '.join(str(int(channel)) for channel in color)))

  if 'brightness' in new_state:
    brightness = _int_or(new_state['brightness'], None)
    if brightness is None or not 0 <= brightness <= current['maxBrightness']:
      return None
    writes.append(('brightness', brightness))

  # Last, so the controller is switched on with the values above.
  if 'enabled' in new_state:
    writes.append(('enabled', 1 if new_state['enabled'] else 0))

  for attribute, value in writes:
    if not _write(os.path.join(directory, attribute), value):
      break

  return get_state()
