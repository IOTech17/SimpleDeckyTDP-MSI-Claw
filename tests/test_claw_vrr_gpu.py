"""Tests for the VRR 30-120 Hz fix and the GPU efficiency mode."""
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import stubs

stubs.install()

import claw_features  # noqa: E402
import claw_gpu  # noqa: E402
import claw_vrr  # noqa: E402


# The factory EDID read on a retail Claw 8 EX AI+ (BIOS E1T91IMS.10E).
FACTORY_EDID = bytes.fromhex(
  '00ffffffffffff000e77010800000000'
  '00220104a5110b7803b241a5544c9e24'
  '0d4e5300000001010101010101010101'
  '0101010101013e7b80a070b040403020'
  '660cac6b000000189f3d80a070b04040'
  '3020660cac6b00000018000000fd0030'
  '78989820010a202020202020000000fc'
  '00504e383030375142312d320a2001ef'
  '7020790200810014741a000003013078'
  '00000000000078000000008000000000'
  + '00' * 80 + '00' * 14 + '9e90'
)


def factory_edid():
  return FACTORY_EDID


class FakeOstree:
  """rpm-ostree kargs / initramfs-etc, with an optional failing command."""

  def __init__(self, kargs='quiet'):
    self.kargs = kargs.split()
    self.tracked = set()
    self.fail = None

  def __call__(self, command):
    _, verb, *options = command
    if self.fail and any(self.fail in option for option in options):
      return False, 'boom'
    for option in options:
      flag, _, value = option.partition('=')
      if flag == '--append-if-missing' and value not in self.kargs:
        self.kargs.append(value)
      elif flag == '--delete-if-present' and value in self.kargs:
        self.kargs.remove(value)
      elif flag == '--track':
        self.tracked.add(value)
      elif flag == '--untrack':
        self.tracked.discard(value)
    return True, ' '.join(self.kargs)


class VrrTests(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.mkdtemp(prefix='sdtdp-vrr-')
    self.addCleanup(shutil.rmtree, self.tmp, True)
    self.firmware = os.path.join(self.tmp, 'firmware')
    self.cmdline = os.path.join(self.tmp, 'cmdline')
    self.panel = os.path.join(self.tmp, 'card0-eDP-1', 'edid')
    os.makedirs(os.path.dirname(self.panel))
    self.set_panel(factory_edid())
    stubs.write(self.cmdline, 'quiet')
    self.ostree = FakeOstree()
    claw_vrr._job.update(busy=False, error=None)
    for name, value in (
      ('FIRMWARE_DIR', self.firmware),
      ('EDID_DIR', os.path.join(self.firmware, 'edid')),
      ('EDID_GLOB', os.path.join(self.tmp, 'card*-eDP-1', 'edid')),
      ('CMDLINE_PATH', self.cmdline),
      ('_has_rpm_ostree', lambda: True),
      ('_run', lambda command: self.ostree(command)),
    ):
      patcher = mock.patch.object(claw_vrr, name, value)
      patcher.start()
      self.addCleanup(patcher.stop)

  def set_panel(self, data):
    with open(self.panel, 'wb') as file:
      file.write(data)

  def files(self):
    return sorted(name for _, _, names in os.walk(self.firmware) for name in names)

  def test_only_range_and_checksums_change(self):
    before, after = factory_edid(), claw_vrr.widen(factory_edid())
    self.assertTrue(claw_vrr.is_known_edid(before))
    self.assertEqual(claw_vrr.vrr_range(before), (48, 120))
    self.assertEqual(claw_vrr.panel_id(before), 'CSW0801')
    self.assertEqual(claw_vrr.vrr_range(after), (30, 120))
    changed = {i for i in range(256) if before[i] != after[i]}
    self.assertEqual(changed - {127, 254, 255}, {95, 142})
    self.assertTrue(claw_vrr.checksums_ok(after))

  def test_on_and_off_leaves_nothing_behind(self):
    self.assertTrue(claw_vrr.set_enabled(True))
    self.assertIn(f'drm.edid_firmware=eDP-1:edid/{claw_vrr.EDID_FILE}', self.ostree.kargs)
    self.assertEqual(self.files(), [claw_vrr.PATH_MARKER, claw_vrr.EDID_FILE])
    self.assertEqual(len(self.ostree.tracked), 1)
    state = claw_vrr.get_state()
    self.assertEqual((state['supported'], state['enabled'], state['active']), (True, True, False))
    self.assertTrue(claw_vrr.set_enabled(False))
    self.assertEqual((self.ostree.kargs, self.ostree.tracked, self.files()), (['quiet'], set(), []))

  def test_off_then_on_before_restarting(self):
    claw_vrr.set_enabled(True)
    stubs.write(self.cmdline, ' '.join(self.ostree.kargs))
    self.set_panel(claw_vrr.widen(factory_edid()))
    self.assertTrue(claw_vrr.set_enabled(False))
    self.assertTrue(claw_vrr.get_state()['supported'])
    self.assertTrue(claw_vrr.set_enabled(True))
    self.assertTrue(claw_vrr.get_state()['enabled'])

  def test_unknown_panel_is_refused(self):
    edid = bytearray(factory_edid())
    edid[20] ^= 1
    claw_vrr._fix_checksums(edid)
    self.set_panel(bytes(edid))
    self.assertEqual(claw_vrr.get_state()['reason'], 'unknown_panel')
    self.assertFalse(claw_vrr.set_enabled(True))
    self.assertEqual((self.ostree.kargs, self.files()), (['quiet'], []))

  def test_a_firmware_path_set_by_the_user_stays(self):
    argument = f'firmware_class.path={self.firmware}'
    self.ostree = FakeOstree(argument)
    self.assertTrue(claw_vrr.set_enabled(True))
    self.assertTrue(claw_vrr.set_enabled(False))
    self.assertEqual(self.ostree.kargs, [argument])

  def test_another_screen_in_our_argument_stays(self):
    claw_vrr.set_enabled(True)
    ours = f'drm.edid_firmware=eDP-1:edid/{claw_vrr.EDID_FILE}'
    self.ostree.kargs.remove(ours)
    self.ostree.kargs.append(f'{ours},HDMI-A-1:edid/tv.bin')
    self.assertTrue(claw_vrr.set_enabled(False))
    self.assertIn('drm.edid_firmware=HDMI-A-1:edid/tv.bin', self.ostree.kargs)
    self.assertIn(f'firmware_class.path={self.firmware}', self.ostree.kargs)

  def test_can_be_turned_off_next_to_another_override(self):
    claw_vrr.set_enabled(True)
    self.ostree.kargs.append('drm.edid_firmware=HDMI-A-1:edid/tv.bin')
    self.assertTrue(claw_vrr.get_state()['supported'])

  def test_uninstall_hands_over_to_systemd(self):
    claw_vrr.remove_if_ours()  # nothing to remove
    claw_vrr.set_enabled(True)
    run_dir = os.path.join(self.tmp, 'run')
    os.makedirs(run_dir)
    commands = []
    real_mkdtemp = tempfile.mkdtemp
    with mock.patch.object(claw_vrr, '_run', lambda command: (commands.append(command), (True, ''))[1]), \
         mock.patch.object(claw_vrr.tempfile, 'mkdtemp', lambda prefix, dir: real_mkdtemp(prefix=prefix, dir=run_dir)):
      claw_vrr.remove_if_ours()
    self.assertEqual((len(commands), commands[0][0]), (1, 'systemd-run'))
    # The copy must work without the plugin. No rpm-ostree here: it gives up.
    script, plugin = commands[0][-2:]
    self.assertTrue(os.path.exists(os.path.join(plugin, 'main.py')))
    with open(script, encoding='utf-8') as file:
      source = file.read().replace('REMOVE_DELAY_S = 120', 'REMOVE_DELAY_S = 0').replace('REMOVE_TRIES = 20', 'REMOVE_TRIES = 1').replace('REMOVE_RETRY_S = 30', 'REMOVE_RETRY_S = 0')
    for path in (plugin, os.path.join(self.tmp, 'gone')):
      with open(script, 'w', encoding='utf-8') as file:
        file.write(source)
      result = subprocess.run(['python3', '-I', '-B', script, path], capture_output=True, text=True, check=False)
      self.assertEqual((result.returncode, os.listdir(run_dir)), (0, []), result.stderr)
      if path == plugin:
        self.assertIn('installed again', result.stderr)
      else:
        self.assertNotIn('installed again', result.stderr)
      os.makedirs(os.path.dirname(script))

  def test_foreign_settings_are_left_alone(self):
    for argument in ('drm.edid_firmware=eDP-1:edid/other.bin', 'firmware_class.path=/usr/local/fw'):
      self.ostree = FakeOstree(argument)
      self.assertFalse(claw_vrr.set_enabled(True))
      claw_vrr.set_enabled(False)
      self.assertEqual((self.ostree.kargs, self.files()), ([argument], []))

  def test_firmware_path_stays_while_others_use_it(self):
    claw_vrr.set_enabled(True)
    stubs.write(os.path.join(self.firmware, 'intel', 'ish.bin'), 'x')
    self.assertTrue(claw_vrr.set_enabled(False))
    self.assertIn(f'firmware_class.path={self.firmware}', self.ostree.kargs)

  def test_failed_kargs_roll_back(self):
    self.ostree.fail = '--append-if-missing'
    self.assertFalse(claw_vrr.set_enabled(True))
    self.assertEqual((self.ostree.kargs, self.ostree.tracked, self.files()), (['quiet'], set(), []))
    self.assertIn('boom', claw_vrr.get_state()['error'])

  def test_failed_untrack_keeps_the_file(self):
    claw_vrr.set_enabled(True)
    self.ostree.fail = '--untrack'
    self.assertFalse(claw_vrr.set_enabled(False))
    self.assertEqual(self.files(), [claw_vrr.PATH_MARKER, claw_vrr.EDID_FILE])
    self.ostree.fail = None
    self.assertTrue(claw_vrr.set_enabled(False))
    self.assertEqual(self.files(), [])


class GpuTests(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.mkdtemp(prefix='sdtdp-gpu-')
    self.addCleanup(shutil.rmtree, self.tmp, True)
    self.path = os.path.join(self.tmp, 'power_profile')
    patcher = mock.patch.object(claw_gpu, 'POWER_PROFILE_GLOB', self.path)
    patcher.start()
    self.addCleanup(patcher.stop)

  def test_unsupported_without_the_file(self):
    self.assertFalse(claw_gpu.supports_efficiency_mode())
    self.assertFalse(claw_gpu.set_efficiency_mode(True))

  def test_unsupported_with_one_profile(self):
    stubs.write(self.path, '[base]')
    self.assertFalse(claw_gpu.supports_efficiency_mode())

  def test_writes_one_word_and_checks_it(self):
    stubs.write(self.path, '[base]    power_saving\n')
    self.assertTrue(claw_gpu.supports_efficiency_mode())
    self.assertFalse(claw_gpu.efficiency_mode_enabled())
    # a plain file reads back what was written, without brackets
    self.assertFalse(claw_features.set_gpu_efficiency(True))
    self.assertEqual(stubs.read(self.path), 'power_saving')
    self.assertNotIn('gpuEfficiency', claw_features.get_settings())
    stubs.write(self.path, 'base [power_saving]')
    self.assertTrue(claw_features.set_gpu_efficiency(True))
    self.assertTrue(claw_features.get_settings()['gpuEfficiency'])


class LoadReaderTests(unittest.TestCase):
  def setUp(self):
    self.gt = tempfile.mkdtemp(prefix='sdtdp-gt-')
    self.addCleanup(shutil.rmtree, self.gt, True)
    for name in ('gtidle', 'freq0/throttle'):
      os.makedirs(os.path.join(self.gt, name))
    self.now = 100.0
    for target, name, value in ((claw_gpu, 'GT_GLOB', self.gt), (claw_gpu.time, 'monotonic', lambda: self.now)):
      patcher = mock.patch.object(target, name, value)
      patcher.start()
      self.addCleanup(patcher.stop)

  def set(self, idle, reasons, clock=1000):
    stubs.write(os.path.join(self.gt, 'freq0/act_freq'), str(clock))
    stubs.write(os.path.join(self.gt, 'freq0/rp0_freq'), '2300')
    stubs.write(os.path.join(self.gt, 'gtidle/idle_residency_ms'), str(idle))
    stubs.write(os.path.join(self.gt, 'freq0/throttle/reasons'), reasons)

  def test_busy_share_and_limit(self):
    reader = claw_gpu.LoadReader()
    self.set(5000, 'none\n')
    self.assertEqual(reader.read(), (None, False))
    self.now += 1
    self.set(5250, 'pl2\n')
    busy, limited = reader.read()
    self.assertAlmostEqual(busy, 75)
    self.assertTrue(limited)
    self.now += 1
    self.set(10, 'thermal')  # the counter started again
    self.assertEqual(reader.read(), (None, False))

  def test_boosting_into_the_limit_is_not_a_shortage(self):
    reader = claw_gpu.LoadReader()
    for clock, limited in ((2300, None), (1000, True), (0, None), ('', None)):
      self.set(5000, 'pl2', clock)
      self.assertEqual(reader.read()[1], limited)
      self.assertTrue(reader.flagged)

  def test_unknown_when_it_cannot_be_read(self):
    self.assertEqual(claw_gpu.LoadReader().read(), (None, None))
    with mock.patch.object(claw_gpu, 'GT_GLOB', '/nonexistent/gt0'):
      self.assertEqual(claw_gpu.LoadReader().read(), (None, None))


class PowerReaderTests(unittest.TestCase):
  def test_watts_between_two_reads(self):
    directory = tempfile.mkdtemp(prefix='sdtdp-rapl-')
    self.addCleanup(shutil.rmtree, directory, True)
    path = os.path.join(directory, 'energy_uj')
    now = 100.0
    with mock.patch.object(claw_gpu, 'ENERGY_PATH', path), \
        mock.patch.object(claw_gpu.time, 'monotonic', lambda: now):
      reader = claw_gpu.PowerReader()
      self.assertIsNone(reader.read())  # no such file
      # First read, 14 W, counter wrapped, 20 W, counter standing still.
      for energy, watts in ((50e6, None), (64e6, 14), (1e6, None), (21e6, 20), (21e6, None)):
        stubs.write(path, str(int(energy)))
        self.assertEqual(reader.read(), watts)
        now += 1


if __name__ == '__main__':
  unittest.main()
