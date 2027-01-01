"""MSI Claw 8 EX AI+ extras: burst (PL2) limit, platform profile, fan presets,
joystick ring lighting and detection of other tools fighting the plugin.

Settings live under the "msiClaw" key of the plugin settings. They are global
(not per game). Hardware access is in devices/msi_wmi.py and devices/msi_rgb.py.
"""
import os
import time

import advanced_options
import claw_gpu
import decky_plugin
import device_utils
from claw_autotune import autotune
from devices import msi_rgb, msi_wmi
from plugin_settings import get_saved_settings, set_setting

SETTINGS_KEY = 'msiClaw'
# MSI mode restored when the plugin stops using "custom" and none was chosen.
DEFAULT_FIRMWARE_PROFILE = 'balanced'
# Lighting brightness used when it is turned on while reading 0.
DEFAULT_RGB_BRIGHTNESS = 50
RGB_FIELDS = ('enabled', 'effect', 'speed', 'color', 'brightness')

FAN_AUTO = 'auto'
FAN_QUIET = 'quiet'
FAN_PERFORMANCE = 'performance'
FAN_MODES = [FAN_AUTO, FAN_QUIET, FAN_PERFORMANCE]

# Quiet lowers the four cooler points by 15 % (and lets the fans stop below the
# second point); the two hottest points keep the
# firmware value so cooling under load is never below MSI's default.
QUIET_SCALE = 0.85
QUIET_POINTS = 4
# Performance adds 15 % of full speed to every point.
PERFORMANCE_BOOST = 38

# A TDP that differs from what the plugin wrote this long after the write is
# reported as overridden by another tool.
OVERRIDE_GRACE_S = 5

_last_tdp = {'pl1': None, 'time': 0.0}


def is_supported():
  return device_utils.is_msi_claw_8_ex_ai()


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
def get_settings():
  value = get_saved_settings().get(SETTINGS_KEY)
  return dict(value) if isinstance(value, dict) else {}


def update_settings(**changes):
  settings = get_settings()
  settings.update(changes)
  set_setting(SETTINGS_KEY, settings)
  return settings


# ---------------------------------------------------------------------------
# TDP: burst limit and record of what was applied
# ---------------------------------------------------------------------------
def burst_limit_for(tdp):
  """PL2 (watts) to use for a given PL1: the custom burst limit if enabled,
  otherwise the TDP itself (upstream behaviour). Never below the TDP.
  No bursts while Autotune compares TDPs or follows a target frame rate: they
  would hide what a TDP sustains."""
  if autotune.learning():
    return tdp
  settings = get_settings()
  burst = settings.get('burstLimit')
  if settings.get('burstEnabled') and isinstance(burst, int):
    return max(tdp, burst)
  return tdp


def burst_limit_range():
  limits = msi_wmi.fw_attr_limits(msi_wmi.PL2_ATTR)
  return list(limits) if limits else None


def record_applied_tdp(pl1_watts):
  _last_tdp['pl1'] = pl1_watts
  _last_tdp['time'] = time.monotonic()


def forget_applied_tdp():
  """Stop comparing against the last TDP (e.g. after resume, until the
  frontend has re-applied it)."""
  _last_tdp['pl1'] = None


def plugin_controls_tdp():
  # The same check cpu_utils.set_tdp uses before writing any limit.
  return bool(advanced_options.tdp_control_enabled())


def on_tdp_control_changed(enabled):
  """Called when "Enable TDP Controls" is switched.

  Off: the plugin stops writing limits, so leave the "custom" mode it used
  (otherwise the last TDP stays in force with nothing controlling it) and go
  back to the saved MSI mode, or Balanced. On: take "custom" again; the TDP
  itself is re-applied by the frontend's polling or the next slider move.
  """
  forget_applied_tdp()
  if enabled:
    ensure_custom_profile()
  elif msi_wmi.get_platform_profile() == msi_wmi.CUSTOM_PROFILE:
    # The MSI mode sets its own limit in one RAPL domain only; the last TDP left
    # in the other one would still cap it.
    import cpu_utils
    cpu_utils.release_msi_power_limits()
    msi_wmi.set_platform_profile(get_settings().get('platformProfile') or DEFAULT_FIRMWARE_PROFILE)


def ensure_custom_profile():
  """Select the MSI "custom" shift mode, needed for TDPs above the firmware
  mode's own limit. Only written when it is not already active, because the
  EC reprograms its limits a few seconds after every mode change."""
  if msi_wmi.CUSTOM_PROFILE in msi_wmi.platform_profile_choices() \
      and msi_wmi.get_platform_profile() != msi_wmi.CUSTOM_PROFILE:
    msi_wmi.set_platform_profile(msi_wmi.CUSTOM_PROFILE)


# ---------------------------------------------------------------------------
# Fan presets
# ---------------------------------------------------------------------------
# Firmware fan curve read on a retail Claw 8 EX AI+ (board MS-1T91, BIOS
# E1T91IMS.10E), identical for both fans: (degrees C, pwm 0-255).
KNOWN_FIRMWARE_CURVES = {
  'MS-1T91': [(47, 153), (50, 163), (57, 173), (64, 188), (71, 204), (78, 214)],
}
# The EC stores pwm as percent, so a read-back can be off by about 1 %.
PWM_TOLERANCE = 3


def _as_curve(points):
  try:
    return [(int(temp), int(pwm)) for temp, pwm in points]
  except (TypeError, ValueError):
    return None


def _acceptable_capture(curve, known):
  """A captured curve is trusted only if it cools at least as hard as the
  known firmware curve. This rejects tables left behind by a custom preset
  (e.g. Quiet surviving a warm reboot), which would otherwise compound."""
  if not msi_wmi.is_valid_curve(curve):
    return False
  if not known:
    return True
  return all(pwm >= known_pwm - PWM_TOLERANCE for (_, pwm), (_, known_pwm) in zip(curve, known))


def base_fan_curves():
  """{channel: firmware curve} used to derive the presets, or None."""
  if not msi_wmi.supports_fan_curve():
    return None
  settings = get_settings()
  saved = settings.get('fanBaseCurves')
  if isinstance(saved, dict):
    try:
      curves = {int(channel): _as_curve(curve) for channel, curve in saved.items()}
    except (TypeError, ValueError):
      curves = {}  # corrupt entry: capture again below
    if set(curves) == set(msi_wmi.FAN_CHANNELS) and all(msi_wmi.is_valid_curve(c) for c in curves.values()):
      return curves

  known = KNOWN_FIRMWARE_CURVES.get(device_utils.get_board_name())
  curves = {}
  for channel in msi_wmi.FAN_CHANNELS:
    captured = None if msi_wmi.fan_mode_is_custom() else msi_wmi.read_fan_curve(channel)
    if captured and _acceptable_capture(captured, known):
      curves[channel] = captured
    elif known:
      curves[channel] = list(known)
    else:
      return None

  update_settings(fanBaseCurves={str(channel): [list(point) for point in curve]
                                 for channel, curve in curves.items()})
  return curves


def _monotonic(pwms):
  result = []
  for pwm in pwms:
    result.append(max(pwm, result[-1]) if result else pwm)
  return result


def preset_curve(mode, base):
  temps = [temp for temp, _ in base]
  pwms = [pwm for _, pwm in base]
  if mode == FAN_QUIET:
    pwms = [int(pwm * QUIET_SCALE) if index < QUIET_POINTS else pwm for index, pwm in enumerate(pwms)]
    # In custom mode the EC runs the fans at the first point's speed at any
    # temperature below it (measured: ~3000 rpm at 45 C), while MSI's own
    # mode stops them. 0 lets them stop below the second point.
    pwms[0] = 0
  elif mode == FAN_PERFORMANCE:
    pwms = [min(255, pwm + PERFORMANCE_BOOST) for pwm in pwms]
  return list(zip(temps, _monotonic(pwms)))


def available_fan_modes():
  if not msi_wmi.supports_fan_curve():
    return []
  return FAN_MODES if base_fan_curves() else [FAN_AUTO]


def apply_fan_mode(mode):
  if mode not in available_fan_modes():
    return False
  if mode == FAN_AUTO:
    return msi_wmi.set_fan_auto()
  base = base_fan_curves()
  return msi_wmi.set_fan_curves({channel: preset_curve(mode, curve) for channel, curve in base.items()})


def set_fan_mode(mode):
  if not apply_fan_mode(mode):
    return False
  update_settings(fanMode=mode)
  return True


# ---------------------------------------------------------------------------
# Platform profile
# ---------------------------------------------------------------------------
def set_platform_profile(profile):
  """Set the EC shift mode, or pass None to leave it to the firmware. Only
  allowed while the plugin does not control TDP (it then owns "custom")."""
  if plugin_controls_tdp() or profile == msi_wmi.CUSTOM_PROFILE:
    return False
  if profile is None and msi_wmi.get_platform_profile() == msi_wmi.CUSTOM_PROFILE:
    # "Firmware" must not keep the plugin's custom mode (and its last limits).
    profile_to_write = DEFAULT_FIRMWARE_PROFILE
  else:
    profile_to_write = profile
  if profile_to_write is not None and not msi_wmi.set_platform_profile(profile_to_write):
    return False
  update_settings(platformProfile=profile)
  return True


# ---------------------------------------------------------------------------
# GPU efficiency mode
# ---------------------------------------------------------------------------
def set_gpu_efficiency(enabled):
  if not claw_gpu.set_efficiency_mode(enabled):
    return False
  update_settings(gpuEfficiency=bool(enabled))
  return True


# ---------------------------------------------------------------------------
# Lighting. Steam applies its own setting for the same LEDs each time it starts,
# so restore_rgb puts the choice made here back afterwards.
# ---------------------------------------------------------------------------
def set_rgb(state):
  if not isinstance(state, dict):
    return None
  state = dict(state)
  if state.get('enabled') is True and 'brightness' not in state:
    # The brightness can read 0 (seen after a sleep); turning the lighting on
    # must then show something: use the last brightness set here, or 50 %.
    current = msi_rgb.get_state()
    if current and not current['brightness']:
      state['brightness'] = min(get_settings().get('rgbBrightness') or DEFAULT_RGB_BRIGHTNESS,
                                current['maxBrightness'])
  result = msi_rgb.set_state(state)
  if result and result['brightness'] and result['brightness'] != get_settings().get('rgbBrightness'):
    update_settings(rgbBrightness=result['brightness'])
  if result and all(result[name] == value for name, value in state.items() if name in RGB_FIELDS):
    chosen = {name: result[name] for name in RGB_FIELDS}
    if chosen != get_settings().get('rgb'):
      update_settings(rgb=chosen)
  return result


def restore_rgb():
  """Put the lighting chosen in the plugin back if something changed it. Writes
  only a difference: each write also goes to the controller's flash."""
  chosen = get_settings().get('rgb')
  current = msi_rgb.get_state()
  if not isinstance(chosen, dict) or not current:
    return False
  compared = RGB_FIELDS if chosen.get('enabled') else ('enabled',)
  if all(current[name] == chosen.get(name) for name in compared):
    return False
  current = msi_rgb.set_state({name: chosen[name] for name in compared if name in chosen})
  restored = bool(current) and all(current[name] == chosen.get(name) for name in compared)
  decky_plugin.logger.info(f'{__name__} joystick lighting put back: {restored}')
  return restored


# ---------------------------------------------------------------------------
# Startup / resume
# ---------------------------------------------------------------------------
def apply_saved():
  """Re-apply EC settings the firmware may reset (boot, resume)."""
  if not is_supported():
    return
  try:
    settings = get_settings()
    base_fan_curves()  # capture the firmware curve before any custom mode
    profile = settings.get('platformProfile')
    if profile and not plugin_controls_tdp():
      msi_wmi.set_platform_profile(profile)
    mode = settings.get('fanMode')
    if mode in (FAN_QUIET, FAN_PERFORMANCE):
      apply_fan_mode(mode)
    elif msi_wmi.fan_mode_is_custom():
      # No custom mode saved (e.g. after "Reset plugin settings") but the EC
      # still runs a custom curve: hand the fans back to the firmware.
      msi_wmi.set_fan_auto()
    if settings.get('gpuEfficiency'):
      claw_gpu.set_efficiency_mode(True)
  except Exception as e:
    decky_plugin.logger.error(f'{__name__} apply_saved {e}')


# ---------------------------------------------------------------------------
# Conflict detection
# ---------------------------------------------------------------------------
def _process_running(name):
  for pid in os.listdir('/proc'):
    if not pid.isdigit():
      continue
    try:
      with open(f'/proc/{pid}/comm') as file:
        if file.read().strip() == name:
          return True
    except Exception:
      continue
  return False


def current_pl1_watts():
  """PL1 the hardware enforces: the lower of the two RAPL domains."""
  import cpu_utils  # local import: cpu_utils imports this module
  values = [cpu_utils.read_sysfs_int(path)
            for path in (cpu_utils.MSI_MMIO_PL1_PATH, cpu_utils.MSI_MSR_PL1_PATH)]
  values = [value for value in values if value]
  return min(values) // cpu_utils.MICROWATTS_PER_WATT if values else None


def get_conflicts():
  """List of {'code', 'detail'} describing other tools that fight the plugin."""
  conflicts = []
  plugins_dir = os.path.dirname(decky_plugin.DECKY_PLUGIN_DIR)
  if os.path.isdir(os.path.join(plugins_dir, 'SimpleDeckyTDP')):
    conflicts.append({'code': 'upstream_plugin', 'detail': 'SimpleDeckyTDP is also installed'})

  if _process_running('hhd'):
    conflicts.append({'code': 'hhd', 'detail': 'Handheld Daemon is running'})

  controls_tdp = plugin_controls_tdp()
  applied = _last_tdp['pl1']
  settled = time.monotonic() - _last_tdp['time'] > OVERRIDE_GRACE_S
  if controls_tdp and applied and settled:
    current = current_pl1_watts()
    if current and current != applied:
      conflicts.append({'code': 'tdp_overridden', 'detail': f'TDP set to {applied} W, now {current} W'})

  settings = get_settings()
  if settings.get('fanMode') in (FAN_QUIET, FAN_PERFORMANCE) and msi_wmi.supports_fan_curve() \
      and not msi_wmi.fan_mode_is_custom():
    conflicts.append({'code': 'fan_overridden', 'detail': 'fans were switched back to firmware control'})

  current_profile = msi_wmi.get_platform_profile()
  if controls_tdp:
    # While the plugin sets TDP it keeps the EC in "custom" mode.
    expected = msi_wmi.CUSTOM_PROFILE if applied and settled and \
      msi_wmi.CUSTOM_PROFILE in msi_wmi.platform_profile_choices() else None
  else:
    expected = settings.get('platformProfile')
  profile = expected
  if profile and current_profile and current_profile != profile:
    conflicts.append({'code': 'profile_overridden', 'detail': f'profile set to {profile}, now {current_profile}'})

  return conflicts


# ---------------------------------------------------------------------------
# Payload for the UI
# ---------------------------------------------------------------------------
def get_state():
  if not is_supported():
    return {'supported': False}
  settings = get_settings()
  return {
    'supported': True,
    'burst': {
      'supported': msi_wmi.supports_fw_tdp(),
      'enabled': bool(settings.get('burstEnabled')),
      'limit': settings.get('burstLimit'),
      'range': burst_limit_range(),
    },
    'platformProfile': {
      # Only offered when the plugin does not set TDP: it then owns "custom".
      'available': not plugin_controls_tdp(),
      'choices': [choice for choice in msi_wmi.platform_profile_choices() if choice != msi_wmi.CUSTOM_PROFILE],
      'current': msi_wmi.get_platform_profile(),
      'saved': settings.get('platformProfile'),
    },
    'fan': {
      'modes': available_fan_modes(),
      'mode': settings.get('fanMode', FAN_AUTO),
      'rpm': msi_wmi.fan_speeds_rpm(),
    },
    'rgb': msi_rgb.get_state(),
    'gpuEfficiency': {
      'supported': claw_gpu.supports_efficiency_mode(),
      'enabled': claw_gpu.efficiency_mode_enabled(),
    },
    'autotune': {'available': bool(plugin_controls_tdp()), **autotune.get_state()},
    'conflicts': get_conflicts(),
  }
