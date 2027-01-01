"""Tests for the MSI WMI / RGB interfaces and the Claw feature layer.

The fake sysfs trees mirror what a retail Claw 8 EX AI+ exposes on Bazzite
(kernel 7.3.6-ogc4): firmware attributes, platform profile, fan hwmon, LED.
"""
import os
import shutil
import tempfile
import unittest
from unittest import mock

import stubs

stubs.install()

import claw_features  # noqa: E402
import cpu_utils  # noqa: E402
import device_utils  # noqa: E402
from devices import msi_rgb, msi_wmi  # noqa: E402

FIRMWARE_CURVE = [(47, 153), (50, 163), (57, 173), (64, 188), (71, 204), (78, 214)]


class FakeClaw(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.mkdtemp(prefix='sdtdp-claw-')
    self.addCleanup(shutil.rmtree, self.tmp, True)

    # firmware attributes
    self.fw = os.path.join(self.tmp, 'fw')
    for name, low, high in [('ppt_pl1_spl', 8, 35), ('ppt_pl2_sppt', 9, 45)]:
      stubs.write(os.path.join(self.fw, name, 'min_value'), low)
      stubs.write(os.path.join(self.fw, name, 'max_value'), high)
      stubs.write(os.path.join(self.fw, name, 'current_value'), 0)

    # platform profiles: the SoC slider and the MSI handler
    soc = os.path.join(self.tmp, 'pp', 'platform-profile-0')
    stubs.write(os.path.join(soc, 'name'), 'SoC Power Slider')
    stubs.write(os.path.join(soc, 'choices'), 'low-power balanced performance')
    stubs.write(os.path.join(soc, 'profile'), 'balanced')
    self.profile_dir = os.path.join(self.tmp, 'pp', 'platform-profile-1')
    stubs.write(os.path.join(self.profile_dir, 'name'), 'msi-wmi-platform')
    stubs.write(os.path.join(self.profile_dir, 'choices'),
                'low-power balanced balanced-performance performance custom')
    stubs.write(os.path.join(self.profile_dir, 'profile'), 'balanced')

    # fan hwmon
    other = os.path.join(self.tmp, 'hwmon', 'hwmon0')
    stubs.write(os.path.join(other, 'name'), 'acpitz')
    self.hwmon = os.path.join(self.tmp, 'hwmon', 'hwmon9')
    stubs.write(os.path.join(self.hwmon, 'name'), 'msi_wmi_platform')
    stubs.write(os.path.join(self.hwmon, 'pwm1_enable'), 2)
    stubs.write(os.path.join(self.hwmon, 'pwm2_enable'), 2)
    for channel in (1, 2):
      stubs.write(os.path.join(self.hwmon, f'fan{channel}_input'), 2400)
      for point, (temp, pwm) in enumerate(FIRMWARE_CURVE, start=1):
        stubs.write(os.path.join(self.hwmon, f'pwm{channel}_auto_point{point}_temp'), temp)
        stubs.write(os.path.join(self.hwmon, f'pwm{channel}_auto_point{point}_pwm'), pwm)

    # LED
    self.led = os.path.join(self.tmp, 'leds', 'go:rgb:joystick_rings')
    for name, value in [('enabled', 'false'), ('effect', 'monocolor'),
                        ('effect_index', 'monocolor breathe chroma rainbow frostfire'),
                        ('speed', 10), ('speed_range', '0-20'), ('brightness', 21),
                        ('max_brightness', 100), ('multi_index', 'red green blue'),
                        ('multi_intensity', '1 90 100')]:
      stubs.write(os.path.join(self.led, name), value)

    patches = [
      (msi_wmi, 'FW_ATTR_DIR', self.fw),
      (msi_wmi, 'PLATFORM_PROFILE_GLOB', os.path.join(self.tmp, 'pp', '*')),
      (msi_wmi, 'HWMON_GLOB', os.path.join(self.tmp, 'hwmon', 'hwmon*')),
      (msi_wmi, 'EC_WRITE_DELAY_S', 0),
      (msi_rgb, 'LED_GLOB', os.path.join(self.tmp, 'leds', '*:rgb:joystick_rings')),
      (device_utils, 'DEVICE_NAME', 'Claw 8 EX AI+ CG3EM Launch Pack'),
      (device_utils, 'BOARD_NAME', 'MS-1T91'),
    ]
    for target, name, value in patches:
      patcher = mock.patch.object(target, name, value)
      patcher.start()
      self.addCleanup(patcher.stop)

    claw_features._last_tdp.update(pl1=None, time=0.0)

    # RAPL domains as the EC leaves them in "balanced" mode
    self.rapl = {}
    for domain, (pl1, pl2) in {'mmio': (25, 37), 'msr': (35, 50)}.items():
      for index, value in ((0, pl1), (1, pl2)):
        path = os.path.join(self.tmp, domain, f'constraint_{index}_power_limit_uw')
        stubs.write(path, value * 1_000_000)
        self.rapl[(domain, index)] = path
    for name, key in [('MSI_MMIO_PL1_PATH', ('mmio', 0)), ('MSI_MMIO_PL2_PATH', ('mmio', 1)),
                      ('MSI_MSR_PL1_PATH', ('msr', 0)), ('MSI_MSR_PL2_PATH', ('msr', 1))]:
      patcher = mock.patch.object(cpu_utils, name, self.rapl[key])
      patcher.start()
      self.addCleanup(patcher.stop)
    self.tdp_control = True
    patcher = mock.patch.object(claw_features, 'plugin_controls_tdp', side_effect=lambda: self.tdp_control)
    patcher.start()
    self.addCleanup(patcher.stop)
    self.saved = {}
    for name, kwargs in [('get_saved_settings', {'side_effect': lambda: self.saved}),
                         ('set_setting', {'side_effect': self.saved.__setitem__})]:
      patcher = mock.patch.object(claw_features, name, **kwargs)
      patcher.start()
      self.addCleanup(patcher.stop)

  def read(self, *parts):
    return stubs.read(os.path.join(*parts))

  def curve(self, channel):
    return [(int(self.read(self.hwmon, f'pwm{channel}_auto_point{p}_temp')),
             int(self.read(self.hwmon, f'pwm{channel}_auto_point{p}_pwm'))) for p in range(1, 7)]


class FirmwareTdpTest(FakeClaw):
  def test_limits_from_firmware(self):
    self.assertTrue(msi_wmi.supports_fw_tdp())
    self.assertEqual(msi_wmi.fw_attr_limits('ppt_pl1_spl'), (8, 35))
    # A firmware range different from the built-in fallback proves it is read.
    stubs.write(os.path.join(self.fw, 'ppt_pl1_spl', 'min_value'), 10)
    stubs.write(os.path.join(self.fw, 'ppt_pl1_spl', 'max_value'), 30)
    self.assertEqual(cpu_utils.get_intel_tdp_limits(), [10, 30])

  def test_writes_pl2_before_pl1_and_clamps(self):
    order = []
    real_write = msi_wmi._write

    def recording(path, value):
      order.append(os.path.basename(os.path.dirname(path)))
      return real_write(path, value)

    with mock.patch.object(msi_wmi, '_write', side_effect=recording):
      self.assertEqual(msi_wmi.set_fw_tdp(50, 60), (35, 45))
    self.assertEqual(order, ['ppt_pl2_sppt', 'ppt_pl1_spl'])
    self.assertEqual(self.read(self.fw, 'ppt_pl1_spl', 'current_value'), '35')

  def test_pl2_raised_to_pl1(self):
    self.assertEqual(msi_wmi.set_fw_tdp(20, 9), (20, 20))

  def test_plugin_tdp_uses_firmware_and_burst(self):
    claw_features.update_settings(burstEnabled=True, burstLimit=40)
    self.assertTrue(cpu_utils.set_msi_power_limits(12))
    self.assertEqual(self.read(self.fw, 'ppt_pl1_spl', 'current_value'), '12')
    self.assertEqual(self.read(self.fw, 'ppt_pl2_sppt', 'current_value'), '40')
    self.assertEqual(int(self.read(self.rapl[('msr', 0)])), 12_000_000)
    self.assertEqual(int(self.read(self.rapl[('msr', 1)])), 40_000_000)

  def test_plugin_tdp_selects_custom_shift_mode_once(self):
    with mock.patch.object(msi_wmi, 'set_platform_profile', wraps=msi_wmi.set_platform_profile) as setter:
      cpu_utils.set_msi_power_limits(30)
      cpu_utils.set_msi_power_limits(20)
    self.assertEqual(self.read(self.profile_dir, 'profile'), 'custom')
    self.assertEqual(setter.call_count, 1)  # every mode change makes the EC reprogram itself

  def test_tdp_applied_only_if_rapl_written(self):
    with mock.patch.object(cpu_utils, 'write_rapl_domain', return_value=False):
      self.assertFalse(cpu_utils.set_msi_power_limits(15))  # firmware value alone does not apply PL1

  def test_missing_driver_falls_back(self):
    with mock.patch.object(msi_wmi, 'FW_ATTR_DIR', os.path.join(self.tmp, 'nope')):
      self.assertFalse(msi_wmi.supports_fw_tdp())
      self.assertEqual(cpu_utils.get_intel_tdp_limits(), [8, 35])
      self.assertIsNone(msi_wmi.set_fw_tdp(15, 15))


class PlatformProfileTest(FakeClaw):
  def test_targets_msi_handler_only(self):
    self.tdp_control = False
    self.assertTrue(claw_features.set_platform_profile('performance'))
    self.assertEqual(self.read(self.profile_dir, 'profile'), 'performance')
    self.assertEqual(self.read(self.tmp, 'pp', 'platform-profile-0', 'profile'), 'balanced')

  def test_refused_while_plugin_controls_tdp(self):
    self.assertFalse(claw_features.set_platform_profile('performance'))
    self.assertFalse(claw_features.get_state()['platformProfile']['available'])
    self.tdp_control = False
    self.assertTrue(claw_features.get_state()['platformProfile']['available'])
    self.assertFalse(claw_features.set_platform_profile('custom'))

  def test_firmware_choice_leaves_custom_mode(self):
    cpu_utils.set_msi_power_limits(15)
    self.tdp_control = False
    self.assertTrue(claw_features.set_platform_profile(None))
    self.assertEqual(self.read(self.profile_dir, 'profile'), 'balanced')

  def test_disabling_tdp_control_restores_msi_mode(self):
    claw_features.update_settings(platformProfile='performance')
    cpu_utils.set_msi_power_limits(15)
    self.assertEqual(self.read(self.profile_dir, 'profile'), 'custom')
    claw_features.on_tdp_control_changed(False)
    self.assertEqual(self.read(self.profile_dir, 'profile'), 'performance')
    # The last TDP must not stay in force under the MSI mode.
    for path in (cpu_utils.MSI_MMIO_PL1_PATH, cpu_utils.MSI_MSR_PL1_PATH, cpu_utils.MSI_MSR_PL2_PATH):
      self.assertEqual(cpu_utils.read_sysfs_int(path), cpu_utils.claw_tdp_range()[1] * 1_000_000)

  def test_smt_is_never_written(self):
    path = os.path.join(self.tmp, 'smt')
    stubs.write(path, 'on')
    with mock.patch.object(cpu_utils, 'SMT_PATH', path):
      self.assertFalse(cpu_utils.supports_smt())
      cpu_utils.set_smt(False)
    self.assertEqual(self.read(path), 'on')

  def test_options_without_effect_are_hidden(self):
    import advanced_options
    with mock.patch.object(advanced_options, 't', lambda key, text: text):
      names = {option['statePath'] for option in advanced_options.get_default_options()}
    self.assertIn('forceDisableTdpOnResume', names)
    self.assertFalse(names & {'maxTdpOnResume', 'forceDisableSuspendActions'})

  def test_reenabling_tdp_control_takes_custom_without_false_conflict(self):
    cpu_utils.set_msi_power_limits(15)
    claw_features._last_tdp['time'] -= claw_features.OVERRIDE_GRACE_S + 1
    self.tdp_control = False
    claw_features.on_tdp_control_changed(False)
    claw_features.set_platform_profile('balanced')
    self.tdp_control = True
    claw_features.on_tdp_control_changed(True)
    self.assertEqual(self.read(self.profile_dir, 'profile'), 'custom')
    self.assertEqual(claw_features.get_conflicts(), [])

  def test_advanced_option_toggle_reaches_claw_features(self):
    import advanced_options
    with mock.patch.object(advanced_options, 'get_setting', return_value=True), \
         mock.patch.object(claw_features, 'on_tdp_control_changed') as changed:
      advanced_options.handle_advanced_option_change({'enableTdpControl': False})
      changed.assert_called_once_with(False)
      changed.reset_mock()
      advanced_options.handle_advanced_option_change({'enableTdpControl': True})
      changed.assert_not_called()  # unchanged: nothing to do

  def test_rejects_unknown_profile(self):
    self.tdp_control = False
    self.assertFalse(claw_features.set_platform_profile('turbo'))
    self.assertNotIn('platformProfile', claw_features.get_settings())

  def test_none_leaves_firmware_alone(self):
    self.tdp_control = False
    self.assertTrue(claw_features.set_platform_profile(None))
    self.assertEqual(self.read(self.profile_dir, 'profile'), 'balanced')

  def test_custom_hidden_from_ui(self):
    self.assertNotIn('custom', claw_features.get_state()['platformProfile']['choices'])


class FanTest(FakeClaw):
  def test_curve_validation(self):
    self.assertTrue(msi_wmi.is_valid_curve(FIRMWARE_CURVE))
    self.assertFalse(msi_wmi.is_valid_curve([(0, 0)] * 6))                     # temps reading 0
    self.assertFalse(msi_wmi.is_valid_curve(FIRMWARE_CURVE[:5]))               # too few points
    self.assertFalse(msi_wmi.is_valid_curve([(47, 200)] + FIRMWARE_CURVE[1:]))  # pwm falls
    self.assertFalse(msi_wmi.is_valid_curve([(47000, 153)] + FIRMWARE_CURVE[1:]))  # millidegrees

  def test_quiet_keeps_hot_points(self):
    self.assertTrue(claw_features.set_fan_mode('quiet'))
    curve = self.curve(1)
    self.assertEqual(curve, self.curve(2))
    self.assertEqual(curve[4:], FIRMWARE_CURVE[4:])
    self.assertEqual(curve[0][1], 0)  # fans may stop when cool, as in MSI's mode
    self.assertTrue(all(new <= old for (_, new), (_, old) in zip(curve, FIRMWARE_CURVE)))
    self.assertTrue(msi_wmi.is_valid_curve(curve))
    self.assertEqual(self.read(self.hwmon, 'pwm1_enable'), '1')

  def test_performance_never_below_firmware(self):
    self.assertTrue(claw_features.set_fan_mode('performance'))
    curve = self.curve(1)
    self.assertTrue(all(new >= old for (_, new), (_, old) in zip(curve, FIRMWARE_CURVE)))
    self.assertTrue(all(pwm <= 255 for _, pwm in curve))

  def test_auto_restores_firmware_control(self):
    claw_features.set_fan_mode('quiet')
    self.assertTrue(claw_features.set_fan_mode('auto'))
    self.assertEqual(self.read(self.hwmon, 'pwm1_enable'), '2')

  def test_base_curve_captured_once_in_auto_mode(self):
    claw_features.set_fan_mode('quiet')
    saved = self.saved['msiClaw']['fanBaseCurves']
    self.assertEqual([tuple(p) for p in saved['1']], FIRMWARE_CURVE)
    claw_features.set_fan_mode('performance')  # base stays the firmware curve, not quiet's
    self.assertTrue(all(new >= old for (_, new), (_, old) in zip(self.curve(1), FIRMWARE_CURVE)))

  def test_leftover_quiet_tables_are_not_taken_as_firmware(self):
    # Quiet tables survived a warm reboot; driver reports auto with them loaded.
    quiet = claw_features.preset_curve('quiet', FIRMWARE_CURVE)
    for channel in (1, 2):
      for point, (temp, pwm) in enumerate(quiet, start=1):
        stubs.write(os.path.join(self.hwmon, f'pwm{channel}_auto_point{point}_pwm'), pwm)
    claw_features.set_fan_mode('quiet')
    self.assertEqual(self.curve(1), quiet)  # derived from the known firmware curve, not compounded

  def test_each_fan_gets_its_own_preset(self):
    louder = [(temp, min(255, pwm + 20)) for temp, pwm in FIRMWARE_CURVE]
    for point, (temp, pwm) in enumerate(louder, start=1):
      stubs.write(os.path.join(self.hwmon, f'pwm2_auto_point{point}_pwm'), pwm)
    claw_features.set_fan_mode('quiet')
    self.assertEqual(self.curve(2)[4:], louder[4:])  # fan 2's hot points kept, not fan 1's

  def test_failed_write_forces_firmware_control(self):
    real_write = msi_wmi._write
    calls = {'n': 0}

    def failing(path, value):
      calls['n'] += 1
      if calls['n'] == 5:
        return False
      return real_write(path, value)

    stubs.write(os.path.join(self.hwmon, 'pwm1_enable'), 2)
    with mock.patch.object(msi_wmi, '_write', side_effect=failing) as write:
      self.assertFalse(claw_features.set_fan_mode('quiet'))
    self.assertEqual(calls['n'], 6)  # stopped at the failure, then forced auto
    self.assertEqual(write.call_args.args, (os.path.join(self.hwmon, 'pwm1_enable'), 2))
    self.assertNotEqual(self.saved.get('msiClaw', {}).get('fanMode'), 'quiet')

  def test_settings_reset_hands_fans_back_to_firmware(self):
    claw_features.set_fan_mode('quiet')
    self.saved.clear()  # "Reset plugin settings"
    self.assertEqual(claw_features.available_fan_modes(), claw_features.FAN_MODES)
    claw_features.apply_saved()
    self.assertEqual(self.read(self.hwmon, 'pwm1_enable'), '2')

  def test_invalid_firmware_curve_offers_auto_only_on_unknown_board(self):
    for point in range(1, 7):
      stubs.write(os.path.join(self.hwmon, f'pwm1_auto_point{point}_temp'), 0)
    with mock.patch.object(device_utils, 'BOARD_NAME', 'MS-FUTURE'):
      self.assertEqual(claw_features.available_fan_modes(), ['auto'])
      self.assertFalse(claw_features.set_fan_mode('quiet'))
    self.assertEqual(self.read(self.hwmon, 'pwm1_enable'), '2')

  def test_invalid_capture_falls_back_to_known_curve(self):
    for point in range(1, 7):
      stubs.write(os.path.join(self.hwmon, f'pwm1_auto_point{point}_temp'), 0)
    self.assertTrue(claw_features.set_fan_mode('quiet'))
    self.assertEqual(self.curve(1), claw_features.preset_curve('quiet', FIRMWARE_CURVE))

  def test_corrupt_saved_base_curve_is_recaptured(self):
    claw_features.update_settings(fanBaseCurves={'x': [[1, 2]]}, fanMode='quiet')
    claw_features.apply_saved()
    self.assertEqual(self.read(self.hwmon, 'pwm1_enable'), '1')
    self.assertEqual(self.curve(1), claw_features.preset_curve('quiet', FIRMWARE_CURVE))

  def test_resume_reapplies_custom_mode(self):
    claw_features.set_fan_mode('quiet')
    stubs.write(os.path.join(self.hwmon, 'pwm1_enable'), 2)  # EC reset during suspend
    self.assertIn('fan_overridden', [c['code'] for c in claw_features.get_conflicts()])
    claw_features.apply_saved()
    self.assertEqual(self.read(self.hwmon, 'pwm1_enable'), '1')


class RgbTest(FakeClaw):
  def test_reads_state(self):
    state = msi_rgb.get_state()
    self.assertEqual(state['effects'], ['monocolor', 'breathe', 'chroma', 'rainbow', 'frostfire'])
    self.assertEqual(state['color'], [1, 90, 100])
    self.assertFalse(state['enabled'])

  def _record_writes(self):
    written = []
    real_write = msi_rgb._write

    def recording(path, value):
      written.append((os.path.basename(path), str(value)))
      return real_write(path, value)
    return written, mock.patch.object(msi_rgb, '_write', side_effect=recording)

  def test_requested_values_written_even_if_driver_reports_them(self):
    # After a boot the driver's report can differ from the controller.
    written, patcher = self._record_writes()
    with patcher:
      claw_features.set_rgb({'speed': 10, 'color': [1, 90, 100]})
    self.assertEqual(written, [('speed', '10'), ('multi_intensity', '1 90 100')])

  def test_turning_on_syncs_the_controller_and_switches_on_last(self):
    written, patcher = self._record_writes()
    with patcher:
      state = claw_features.set_rgb({'enabled': True, 'color': [100, 0, 0]})
    self.assertEqual([name for name, _ in written], ['effect', 'speed', 'multi_intensity', 'brightness', 'enabled'])
    self.assertIn(('multi_intensity', '100 0 0'), written)  # requested colour wins
    self.assertEqual(state['color'], [100, 0, 0])

  def test_turning_off_writes_only_enabled(self):
    written, patcher = self._record_writes()
    with patcher:
      claw_features.set_rgb({'enabled': False})
    self.assertEqual(written, [('enabled', '0')])

  def test_rejects_invalid_values(self):
    for bad in [{'effect': 'disco'}, {'speed': 21}, {'brightness': 101},
                {'color': [255, 0, 0]}, {'color': [1, 2]}, 'not a dict']:
      self.assertIsNone(claw_features.set_rgb(bad), bad)
    self.assertEqual(self.read(self.led, 'effect'), 'monocolor')

  def test_turning_on_never_leaves_lighting_dark(self):
    # Seen on a Claw: brightness read 0 after a sleep, so "on" showed nothing.
    stubs.write(os.path.join(self.led, 'brightness'), 0)
    state = claw_features.set_rgb({'enabled': True})
    self.assertEqual(state['brightness'], claw_features.DEFAULT_RGB_BRIGHTNESS)
    claw_features.set_rgb({'brightness': 70})
    claw_features.set_rgb({'enabled': False})
    stubs.write(os.path.join(self.led, 'brightness'), 0)
    self.assertEqual(claw_features.set_rgb({'enabled': True})['brightness'], 70)  # last used

  def test_explicit_zero_brightness_is_respected(self):
    state = claw_features.set_rgb({'enabled': True, 'brightness': 0})
    self.assertEqual(state['brightness'], 0)

  def test_choice_is_put_back_after_steam_changed_it(self):
    claw_features.set_rgb({'enabled': True, 'effect': 'rainbow', 'color': [100, 0, 0], 'brightness': 40})
    self.assertFalse(claw_features.restore_rgb())  # nothing changed: no write
    for name, value in (('enabled', 'false'), ('effect', 'monocolor'), ('multi_intensity', '0 0 100'),
                        ('brightness', 0)):
      stubs.write(os.path.join(self.led, name), value)
    self.assertTrue(claw_features.restore_rgb())
    state = msi_rgb.get_state()
    self.assertEqual((state['enabled'], state['effect'], state['color'], state['brightness']),
                     (True, 'rainbow', [100, 0, 0], 40))

  def test_lighting_turned_off_stays_off(self):
    claw_features.set_rgb({'enabled': False})
    stubs.write(os.path.join(self.led, 'effect'), 'rainbow')
    self.assertFalse(claw_features.restore_rgb())
    stubs.write(os.path.join(self.led, 'enabled'), 'true')
    written, patcher = self._record_writes()
    with patcher:
      self.assertTrue(claw_features.restore_rgb())
    self.assertEqual(written, [('enabled', '0')])

  def test_steams_lighting_is_left_alone_without_a_choice(self):
    written, patcher = self._record_writes()
    with patcher:
      self.assertFalse(claw_features.restore_rgb())
      self.assertIsNone(claw_features.set_rgb({'effect': 'disco'}))  # refused: not remembered
      self.assertFalse(claw_features.restore_rgb())
    self.assertEqual(written, [])

  def test_not_touched_at_startup(self):
    with mock.patch.object(msi_rgb, '_write') as write:
      claw_features.apply_saved()
    write.assert_not_called()


class ConflictTest(FakeClaw):
  def codes(self):
    return [conflict['code'] for conflict in claw_features.get_conflicts()]

  def test_tdp_override_detected_after_grace(self):
    cpu_utils.set_msi_power_limits(15)
    for domain in ('mmio', 'msr'):  # someone rewrote PL1 everywhere
      stubs.write(self.rapl[(domain, 0)], 25_000_000)
    self.assertNotIn('tdp_overridden', self.codes())
    claw_features._last_tdp['time'] -= claw_features.OVERRIDE_GRACE_S + 1
    self.assertIn('tdp_overridden', self.codes())
    # One domain still at 15 W: the hardware enforces the lower one, so fine.
    stubs.write(self.rapl[('msr', 0)], 15_000_000)
    self.assertNotIn('tdp_overridden', self.codes())

  def test_ec_holding_mmio_pl1_high_is_not_a_conflict(self):
    cpu_utils.set_msi_power_limits(15)
    stubs.write(self.rapl[('mmio', 0)], 35_000_000)  # EC ceiling in custom mode
    claw_features._last_tdp['time'] -= claw_features.OVERRIDE_GRACE_S + 1
    self.assertEqual(self.codes(), [])

  def test_no_tdp_conflict_when_tdp_control_off_or_after_resume(self):
    cpu_utils.set_msi_power_limits(15)
    for domain in ('mmio', 'msr'):
      stubs.write(self.rapl[(domain, 0)], 25_000_000)
    claw_features._last_tdp['time'] -= claw_features.OVERRIDE_GRACE_S + 1
    claw_features.forget_applied_tdp()  # resume: wait for the frontend to re-apply
    self.assertNotIn('tdp_overridden', self.codes())
    cpu_utils.set_msi_power_limits(15)
    claw_features._last_tdp['time'] -= claw_features.OVERRIDE_GRACE_S + 1
    for domain in ('mmio', 'msr'):
      stubs.write(self.rapl[(domain, 0)], 25_000_000)
    self.assertIn('tdp_overridden', self.codes())
    self.tdp_control = False
    self.assertNotIn('tdp_overridden', self.codes())

  def test_custom_mode_left_while_controlling_tdp(self):
    cpu_utils.set_msi_power_limits(15)
    claw_features._last_tdp['time'] -= claw_features.OVERRIDE_GRACE_S + 1
    stubs.write(os.path.join(self.profile_dir, 'profile'), 'balanced')  # e.g. another tool
    self.assertIn('profile_overridden', self.codes())

  def test_profile_override_detected(self):
    self.tdp_control = False
    claw_features.set_platform_profile('performance')
    stubs.write(os.path.join(self.profile_dir, 'profile'), 'balanced')
    self.assertIn('profile_overridden', self.codes())

  def test_upstream_plugin_detected(self):
    plugins = os.path.join(self.tmp, 'plugins')
    os.makedirs(os.path.join(plugins, 'SimpleDeckyTDP'))
    with mock.patch.object(claw_features.decky_plugin, 'DECKY_PLUGIN_DIR',
                           os.path.join(plugins, 'SimpleDeckyTDP-MSI-Claw')):
      self.assertIn('upstream_plugin', self.codes())

  def test_not_supported_elsewhere(self):
    with mock.patch.object(device_utils, 'BOARD_NAME', 'Jupiter'), \
         mock.patch.object(device_utils, 'DEVICE_NAME', 'Jupiter'):
      self.assertEqual(claw_features.get_state(), {'supported': False})


if __name__ == '__main__':
  unittest.main()
