"""Tests for the MSI Claw 8 EX AI+ specific backend logic.

Run with:  python3 -m unittest discover -s tests -v
Hardware is simulated with temporary files standing in for sysfs.
"""
import os
import shutil
import tempfile
import unittest
from unittest import mock

import stubs

stubs.install()

import advanced_options  # noqa: E402
import charge_limit  # noqa: E402
import cpu_utils  # noqa: E402
import device_utils  # noqa: E402
import plugin_settings  # noqa: E402
import smart_boost  # noqa: E402

CLAW = 'Claw 8 EX AI+ CG3EM'


class TmpDirTestCase(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.mkdtemp(prefix='sdtdp-test-')

  def tearDown(self):
    shutil.rmtree(self.tmp, ignore_errors=True)

  def as_device(self, name, board=''):
    for attribute, value in [('DEVICE_NAME', name), ('BOARD_NAME', board)]:
      patcher = mock.patch.object(device_utils, attribute, value)
      patcher.start()
      self.addCleanup(patcher.stop)


class DeviceDetectionTest(TmpDirTestCase):
  def test_detects_claw_8_ex(self):
    for name in ['Claw 8 EX AI+ CG3EM', 'Claw 8 EX AI+', 'MS-1T81 CG3EM']:
      self.as_device(name)
      self.assertTrue(device_utils.is_msi_claw_8_ex_ai(), name)

  def test_detects_by_board_name(self):
    self.as_device('Some Future Product Name', board='MS-1T91')
    self.assertTrue(device_utils.is_msi_claw_8_ex_ai())

  def test_detects_retail_launch_pack(self):
    self.as_device('Claw 8 EX AI+ CG3EM Launch Pack', board='MS-1T91')
    self.assertTrue(device_utils.is_msi_claw_8_ex_ai())

  def test_does_not_match_lunar_lake_claw(self):
    self.as_device('Claw 8 AI+ A2VM')
    self.assertFalse(device_utils.is_msi_claw_8_ex_ai())
    self.assertTrue(device_utils.is_msi_claw_ai())


class TdpClampTest(TmpDirTestCase):
  def test_claw_envelope(self):
    self.as_device(CLAW)
    self.assertEqual(cpu_utils.clamp_tdp_for_device(3), 8)
    self.assertEqual(cpu_utils.clamp_tdp_for_device(20), 20)
    self.assertEqual(cpu_utils.clamp_tdp_for_device(40), 35)
    self.assertIsNone(cpu_utils.clamp_tdp_for_device(None))

  def test_other_devices_unclamped(self):
    self.as_device('Jupiter')
    self.assertEqual(cpu_utils.clamp_tdp_for_device(40), 40)
    self.assertEqual(cpu_utils.clamp_tdp_for_device(3), 3)

  def test_claw_slider_range(self):
    self.as_device(CLAW)
    with mock.patch.object(cpu_utils, 'get_intel_max_tdp', return_value=64):
      self.assertEqual(cpu_utils.get_intel_tdp_limits(), [8, 35])


class RaplWriteTest(TmpDirTestCase):
  def setUp(self):
    super().setUp()
    self.as_device(CLAW)
    self.paths = {}
    for domain in ('mmio', 'msr'):
      for constraint in (0, 1):
        path = os.path.join(self.tmp, domain, f'constraint_{constraint}_power_limit_uw')
        stubs.write(path, 25_000_000 if constraint == 0 else 37_000_000)
        self.paths[(domain, constraint)] = path
    for name, key in [('MSI_MMIO_PL1_PATH', ('mmio', 0)), ('MSI_MMIO_PL2_PATH', ('mmio', 1)),
                      ('MSI_MSR_PL1_PATH', ('msr', 0)), ('MSI_MSR_PL2_PATH', ('msr', 1))]:
      patcher = mock.patch.object(cpu_utils, name, self.paths[key])
      patcher.start()
      self.addCleanup(patcher.stop)
    cpu_utils._msr_write_warned = False
    # Never touch a real MSI firmware interface, even when run on a Claw.
    patcher = mock.patch.object(cpu_utils.msi_wmi, 'FW_ATTR_DIR', os.path.join(self.tmp, 'no-fw'))
    patcher.start()
    self.addCleanup(patcher.stop)

  def values(self):
    return {key: int(stubs.read(path)) for key, path in self.paths.items()}

  def test_sets_pl1_and_pl2_to_tdp_in_both_domains(self):
    self.assertTrue(cpu_utils.set_msi_power_limits(12))
    self.assertEqual(set(self.values().values()), {12_000_000})

  def test_clamps_out_of_range_values(self):
    cpu_utils.set_msi_power_limits(60)
    self.assertEqual(set(self.values().values()), {35_000_000})
    cpu_utils.set_msi_power_limits(1)
    self.assertEqual(set(self.values().values()), {8_000_000})

  def assert_pl1_never_exceeds_pl2(self, start, target_tdp, burst=None):
    for domain in ('mmio', 'msr'):
      stubs.write(self.paths[(domain, 0)], start[0] * 1_000_000)
      stubs.write(self.paths[(domain, 1)], start[1] * 1_000_000)
    real_write = cpu_utils.write_sysfs_int
    violations = []

    def checking_write(path, value, log_errors=True):
      result = real_write(path, value, log_errors)
      for domain in ('mmio', 'msr'):
        if int(stubs.read(self.paths[(domain, 0)])) > int(stubs.read(self.paths[(domain, 1)])):
          violations.append((domain, path, value))
      return result

    settings = {'burstEnabled': burst is not None, 'burstLimit': burst}
    with mock.patch.object(cpu_utils, 'write_sysfs_int', side_effect=checking_write), \
         mock.patch.object(cpu_utils.claw_features, 'get_settings', return_value=settings):
      cpu_utils.set_msi_power_limits(target_tdp)
    self.assertEqual(violations, [], f'start={start} tdp={target_tdp} burst={burst}')

  def test_pl1_never_exceeds_pl2_during_writes(self):
    for start in [(25, 37), (8, 8), (35, 35), (10, 45), (30, 30)]:
      for tdp in [8, 15, 25, 33, 35]:
        for burst in [None, 9, 20, 45]:
          self.assert_pl1_never_exceeds_pl2(start, tdp, burst)

  def test_burst_limit_sets_pl2(self):
    with mock.patch.object(cpu_utils.claw_features, 'get_settings',
                           return_value={'burstEnabled': True, 'burstLimit': 40}):
      cpu_utils.set_msi_power_limits(15)
    values = self.values()
    self.assertEqual(values[('mmio', 0)], 15_000_000)
    self.assertEqual(values[('mmio', 1)], 40_000_000)
    self.assertEqual(values[('msr', 1)], 40_000_000)

  def test_burst_limit_never_below_tdp(self):
    with mock.patch.object(cpu_utils.claw_features, 'get_settings',
                           return_value={'burstEnabled': True, 'burstLimit': 10}):
      cpu_utils.set_msi_power_limits(20)
    self.assertEqual(self.values()[('mmio', 1)], 20_000_000)

  def test_locked_msr_is_reported_once_and_mmio_result_returned(self):
    real_write = cpu_utils.write_sysfs_int
    msr_paths = {self.paths[('msr', 0)], self.paths[('msr', 1)]}

    def failing_msr(path, value, log_errors=True):
      return False if path in msr_paths else real_write(path, value, log_errors)

    with mock.patch.object(cpu_utils, 'write_sysfs_int', side_effect=failing_msr), \
         mock.patch.object(cpu_utils.decky_plugin.logger, 'warning') as warning:
      self.assertTrue(cpu_utils.set_msi_power_limits(15))
      cpu_utils.set_msi_power_limits(16)
    self.assertEqual(warning.call_count, 1)

  def test_non_claw_devices_use_upstream_path(self):
    self.as_device('Some Intel Laptop')
    with mock.patch.object(cpu_utils, 'set_msi_power_limits') as claw_writer, \
         mock.patch.object(cpu_utils.subprocess, 'run'):
      cpu_utils.execute_tdp_command(15, '/nonexistent/constraint_*_power_limit_uw')
    claw_writer.assert_not_called()


class ChargeLimitTest(TmpDirTestCase):
  def supply(self, name, supply_type, scope=None, mode=0o644):
    directory = os.path.join(self.tmp, name)
    stubs.write(os.path.join(directory, 'type'), supply_type)
    if scope:
      stubs.write(os.path.join(directory, 'scope'), scope)
    threshold = os.path.join(directory, 'charge_control_end_threshold')
    stubs.write(threshold, 100)
    os.chmod(threshold, mode)
    return threshold

  def find(self):
    pattern = os.path.join(self.tmp, '*')
    real_glob = charge_limit.glob.glob
    with mock.patch.object(charge_limit.glob, 'glob', side_effect=lambda _: real_glob(pattern)):
      return charge_limit.msi_charge_threshold_path()

  def test_picks_system_battery(self):
    self.supply('AC', 'Mains')
    self.supply('hid-controller-battery', 'Battery', scope='Device')
    expected = self.supply('BAT1', 'Battery', scope='System')
    self.assertEqual(self.find(), expected)

  def test_ignores_read_only_threshold(self):
    self.supply('BAT1', 'Battery', mode=0o444)
    self.assertIsNone(self.find())


class ChargeLimitOptionTest(TmpDirTestCase):
  def setUp(self):
    super().setUp()
    self.as_device(CLAW)
    for target, value in [('supports_charge_limit', True), ('get_current_charge_limit', 100)]:
      patcher = mock.patch.object(charge_limit, target, return_value=value)
      patcher.start()
      self.addCleanup(patcher.stop)
    patcher = mock.patch.object(charge_limit, 'set_charge_limit')
    self.set_limit = patcher.start()
    self.addCleanup(patcher.stop)

  def change(self, saved, new):
    with mock.patch.object(advanced_options, 'get_setting', side_effect=lambda key: saved.get(key)):
      advanced_options.handle_advanced_option_change(new)

  def test_enable_applies_limit(self):
    self.change({}, {'enableChargeLimit': True, 'chargeLimit': 80})
    self.set_limit.assert_called_once_with(80, force=True)

  def test_unrelated_change_does_not_touch_battery(self):
    self.change({'enableChargeLimit': True, 'chargeLimit': 80},
                {'enableChargeLimit': True, 'chargeLimit': 80, 'enableTdpControl': False})
    self.change({}, {'enableTdpControl': True})
    self.set_limit.assert_not_called()

  def test_disable_restores_full_charge(self):
    self.change({'enableChargeLimit': True, 'chargeLimit': 80}, {'enableChargeLimit': False, 'chargeLimit': 80})
    self.set_limit.assert_called_once_with(100, force=True)

  def test_option_listed_only_on_claw(self):
    def state_paths():
      with mock.patch.object(advanced_options, 't', side_effect=lambda key, fallback: fallback), \
           mock.patch.object(advanced_options, 'get_nested_setting', return_value=None):
        return [option.get('statePath') for option in advanced_options.get_advanced_options()]

    self.assertIn('chargeLimit', state_paths())
    self.as_device('Some Intel Laptop')
    self.assertNotIn('chargeLimit', state_paths())


class UpstreamSettingsImportTest(TmpDirTestCase):
  def setUp(self):
    super().setUp()
    self.ours = os.path.join(self.tmp, 'SimpleDeckyTDP-MSI-Claw')
    self.upstream = os.path.join(self.tmp, 'SimpleDeckyTDP', 'settings.json')
    stubs.write(self.upstream, '{"from": "upstream"}')
    for name, value in [('settings_directory', self.ours),
                        ('settings_path', os.path.join(self.ours, 'settings.json')),
                        ('upstream_settings_path', self.upstream),
                        ('upstream_import_marker', os.path.join(self.ours, '.upstream_settings_imported'))]:
      patcher = mock.patch.object(plugin_settings, name, value)
      patcher.start()
      self.addCleanup(patcher.stop)

  def test_imports_once_and_not_after_reset(self):
    plugin_settings.import_upstream_settings()
    settings_file = plugin_settings.settings_path
    self.assertTrue(os.path.exists(settings_file))
    os.remove(settings_file)  # what "Reset plugin settings" does
    plugin_settings.import_upstream_settings()
    self.assertFalse(os.path.exists(settings_file))

  def test_existing_settings_are_kept(self):
    stubs.write(plugin_settings.settings_path, '{"from": "ours"}')
    plugin_settings.import_upstream_settings()
    self.assertIn('ours', stubs.read(plugin_settings.settings_path))


class SmartBoostTest(TmpDirTestCase):
  # Real MSI Claw 8 EX AI+ values: cpu -> (base, cpuinfo_max) in kHz
  LAYOUT = {**{cpu: (1_900_000, 4_700_000) for cpu in range(0, 2)},
            **{cpu: (1_600_000, 3_600_000) for cpu in range(2, 10)},
            **{cpu: (1_500_000, 3_100_000) for cpu in range(10, 14)}}

  def setUp(self):
    super().setUp()
    self.as_device(CLAW)
    for cpu, (base, max_khz) in self.LAYOUT.items():
      stubs.write(self.cpufreq(cpu, 'base_frequency'), base)
      stubs.write(self.cpufreq(cpu, 'cpuinfo_max_freq'), max_khz)
      stubs.write(self.cpufreq(cpu, 'cpuinfo_min_freq'), 400_000)
      stubs.write(self.cpufreq(cpu, 'scaling_max_freq'), max_khz)
    for target, kwargs in [
      ('cpufreq_path', {'side_effect': self.cpufreq}),
      ('get_online_cpus', {'return_value': list(self.LAYOUT)}),
    ]:
      patcher = mock.patch.object(smart_boost, target, **kwargs)
      patcher.start()
      self.addCleanup(patcher.stop)
    self.saved = {}
    for target, kwargs in [
      ('get_saved_settings', {'side_effect': lambda: self.saved}),
      ('set_setting', {'side_effect': self.saved.__setitem__}),
    ]:
      patcher = mock.patch.object(smart_boost, target, **kwargs)
      patcher.start()
      self.addCleanup(patcher.stop)

  def cpufreq(self, cpu, attribute):
    return os.path.join(self.tmp, f'cpu{cpu}', attribute)

  def max_freqs(self):
    return [int(stubs.read(self.cpufreq(cpu, 'scaling_max_freq'))) for cpu in self.LAYOUT]

  def test_three_core_classes_detected(self):
    self.assertEqual([len(group) for group in smart_boost.get_cpu_classes()], [2, 8, 4])
    with mock.patch.object(smart_boost.os.path, 'exists', return_value=True), \
         mock.patch.object(smart_boost.device_utils, 'is_intel', return_value=True):
      self.assertTrue(smart_boost.supports_smart_boost())

  def test_caps_are_relative_to_each_class_maximum(self):
    smart_boost.set_smart_boost_caps(True)
    self.assertEqual(self.max_freqs(), [3_400_000] * 2 + [2_500_000] * 8 + [1_800_000] * 4)

  def test_full_removes_caps_with_unbounded_request(self):
    # Not cpuinfo_max_freq: with turbo off that is the base clock and would
    # stick once turbo is enabled again.
    smart_boost.set_smart_boost_caps(True)
    smart_boost.set_smart_boost_caps(False)
    self.assertEqual(set(self.max_freqs()), {smart_boost.UNCAPPED_KHZ})

  def test_uncaps_even_if_flag_was_lost(self):
    smart_boost.set_smart_boost_caps(True)
    self.saved.clear()  # e.g. "Reset plugin settings" while Smart was active
    smart_boost.set_smart_boost_caps(False)
    self.assertEqual(set(self.max_freqs()), {smart_boost.UNCAPPED_KHZ})

  def test_full_leaves_unrelated_limits_alone(self):
    stubs.write(self.cpufreq(0, 'scaling_max_freq'), 2_000_000)  # set by another tool
    smart_boost.set_smart_boost_caps(False)
    self.assertEqual(self.max_freqs()[0], 2_000_000)


if __name__ == '__main__':
  unittest.main()
