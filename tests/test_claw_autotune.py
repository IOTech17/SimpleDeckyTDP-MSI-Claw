"""Tests for Autotune: the search, its frame-rate source and the TDP override."""
import asyncio
import ctypes
import os
import shutil
import socket
import tempfile
import unittest
from unittest import mock

import stubs

stubs.install()

import advanced_options  # noqa: E402
import claw_autotune  # noqa: E402
import claw_features  # noqa: E402
import claw_fps  # noqa: E402
import cpu_utils  # noqa: E402
import plugin_utils  # noqa: E402
from claw_autotune import COMPARE, HOLD, TARGET, TargetTuner, Tuner  # noqa: E402
from plugin_settings import set_setting  # noqa: E402


class Clock:
  now = 0.0

  def __call__(self):
    return self.now


def run(tuner, game, seconds):
  """Feed the frame rate `game(tdp)` for some seconds; returns the TDPs used."""
  used = []
  for _ in range(seconds):
    tuner.clock.now += 1
    tuner.add(game(tuner.tdp))
    used.append(tuner.tdp)
  return used


def knee(watts, fps, slope):
  """A game that gives `fps` from `watts` up and loses `slope` fps per W below."""
  return lambda tdp: fps - max(0, watts - tdp) * slope


class TunerTests(unittest.TestCase):
  def tuner(self, ceiling=30, saved=None):
    return Tuner(8, ceiling, saved, Clock())

  def test_finds_the_knee(self):
    tuner = self.tuner()
    run(tuner, knee(17, 60, 3), 600)
    self.assertEqual((tuner.phase, tuner.tdp), (HOLD, 16))  # 57 fps: exactly 5 % less

  def test_frame_limited_game_goes_to_the_floor(self):
    tuner = self.tuner()
    run(tuner, lambda tdp: 60, 800)
    self.assertEqual((tuner.phase, tuner.tdp), (HOLD, 8))

  def test_power_limited_game_stays_near_the_ceiling(self):
    tuner = self.tuner(ceiling=20)
    run(tuner, lambda tdp: 6 * tdp, 600)
    self.assertEqual((tuner.phase, tuner.tdp), (HOLD, 19))  # 114 fps: exactly 5 % less

  def test_never_leaves_the_allowed_range(self):
    for slope in (0, 0.3, 1, 2.5):
      used = run(self.tuner(ceiling=20), knee(14, 50, slope), 3000)
      self.assertGreaterEqual(min(used), 8)
      self.assertLessEqual(max(used), 20)

  def test_changing_scenes_do_not_lower_the_tdp(self):
    # Severed Steel, 2026-12-31: 70 to 110 fps at a constant 20 W.
    tuner = self.tuner(ceiling=20)
    used = run(tuner, lambda tdp: (70 if tuner.clock.now % 34 < 17 else 110) * tdp / 20, 1700)
    self.assertGreaterEqual(min(used), 17)
    self.assertGreater(sum(tdp == 20 for tdp in used) / len(used), 0.8)

  def test_loading_hitch_retakes_the_window(self):
    tuner = self.tuner()
    run(tuner, lambda tdp: 60, 8)
    run(tuner, lambda tdp: 2, 1)
    run(tuner, lambda tdp: 60, 1)
    self.assertIsNone(tuner.reference)

  def test_heavier_scene_raises_the_tdp(self):
    tuner = self.tuner()
    run(tuner, knee(15, 60, 3), 800)
    held = tuner.tdp
    run(tuner, knee(22, 60, 3), 800)
    self.assertEqual((held, tuner.phase, tuner.tdp), (14, HOLD, 21))

  def test_checks_get_rarer(self):
    tuner = self.tuner()
    run(tuner, lambda tdp: 60, 800)
    self.assertGreater(tuner.interval, claw_autotune.FIRST_CHECK_S)

  def test_searches_again_after_a_while(self):
    tuner = self.tuner()
    run(tuner, lambda tdp: 60, 800)
    tuner.clock.now += claw_autotune.RESCAN_S
    run(tuner, lambda tdp: 60, 10)
    self.assertEqual((tuner.phase, tuner.tdp), (COMPARE, 30))

  def test_saved_result_is_used_then_checked(self):
    tuner = self.tuner(saved=14)
    self.assertEqual((tuner.phase, tuner.tdp, tuner.learning), (HOLD, 14, False))
    run(tuner, knee(20, 60, 3), 600)
    self.assertEqual((tuner.phase, tuner.tdp), (HOLD, 19))

  def test_a_menu_result_does_not_last(self):
    tuner = self.tuner(ceiling=25)
    run(tuner, lambda tdp: 30, 400)  # capped cutscene, then a game at 30 fps
    self.assertEqual(tuner.good, 8)
    used = run(tuner, lambda tdp: 3.6 * tdp, 400)
    self.assertGreaterEqual(min(used[300:]), 23)

  def test_uneven_game_does_not_keep_a_low_tdp(self):
    tuner = self.tuner(ceiling=20)
    run(tuner, lambda tdp: 60, 300)
    self.assertEqual(tuner.good, 8)
    used = run(tuner, lambda tdp: (70 if tuner.clock.now % 34 < 17 else 110) * tdp / 20, 500)
    self.assertGreaterEqual(min(used[400:]), 17)

  def test_stutter_at_a_low_tdp_is_judged(self):
    tuner = self.tuner(ceiling=25)
    def game(tdp):
      if tdp >= 20:
        return 60
      return 5 if tuner.clock.now % 4 == 0 else 60
    used = run(tuner, game, 600)
    self.assertGreaterEqual(min(used[500:]), 19)

  def test_ceiling_at_the_floor(self):
    tuner = self.tuner(ceiling=8)
    run(tuner, lambda tdp: 30, 100)
    self.assertEqual((tuner.phase, tuner.tdp), (HOLD, 8))


class TargetTunerTests(unittest.TestCase):
  def tuner(self, target=60, ceiling=25):
    return TargetTuner(8, ceiling, target, Clock())

  def test_uncapped_game_settles_at_the_target(self):
    used = run(self.tuner(), lambda tdp: 5 * tdp, 300)
    self.assertTrue(all(11 <= tdp <= 13 for tdp in used[60:]), used[60:])

  def test_capped_game_finds_the_lowest_tdp(self):
    tuner = self.tuner()
    used = run(tuner, lambda tdp: min(60, 5 * tdp), 800)
    self.assertTrue(all(11 <= tdp <= 12 for tdp in used[400:]), used[400:])
    self.assertGreater(sum(tdp == 12 for tdp in used[400:]) / 400, 0.9)
    self.assertEqual(tuner.probe_wait, claw_autotune.MAX_PROBE_S)

  def test_returns_to_the_last_tdp_after_a_load(self):
    tuner = self.tuner()
    game = lambda tdp: min(60, 5 * tdp)
    run(tuner, game, 600)
    self.assertEqual(run(tuner, lambda tdp: 3, 8)[-1], 25)
    used = run(tuner, game, 60)
    self.assertTrue(all(tdp <= 12 for tdp in used[10:]), used)

  def test_menu_then_heavier_game_settles(self):
    for load in (0, 8):
      for start in range(300, 330):
        for slope in (2.5, 3, 4):
          tuner = self.tuner()
          run(tuner, lambda tdp: 60, start)
          run(tuner, lambda tdp: 3, load)
          used = run(tuner, lambda tdp: min(60, slope * tdp), 400)
          self.assertGreaterEqual(min(used[200:]), 60 / slope - 2)

  def test_out_of_reach_stays_at_the_ceiling(self):
    used = run(self.tuner(target=120), lambda tdp: 3 * tdp, 300)
    self.assertEqual(set(used), {25})

  def test_heavier_scene_gets_power_quickly(self):
    tuner = self.tuner()
    run(tuner, lambda tdp: 6 * tdp, 300)
    run(tuner, lambda tdp: 3 * tdp, 12)
    self.assertGreaterEqual(tuner.tdp, 19)

  def test_never_leaves_the_allowed_range(self):
    for slope in (0.01, 1, 100):
      used = run(self.tuner(), lambda tdp: slope * tdp, 600)
      self.assertGreaterEqual(min(used), 8)
      self.assertLessEqual(max(used), 25)


class GpuSignalTests(unittest.TestCase):
  def tuner(self, tdp=16):
    tuner = TargetTuner(8, 25, 60, Clock())
    tuner._set_tdp(tdp)
    return tuner

  def feed(self, tuner, seconds, fps, busy, limited, watts=None):
    for _ in range(seconds):
      tuner.clock.now += 1
      tuner.add(fps, busy, limited, watts)
    return tuner.tdp

  def test_adds_power_before_the_rate_falls(self):
    tuner = self.tuner()
    self.assertEqual(self.feed(tuner, 3, 60, 99, True), 17)
    # At most MAX_EXTRA_W, however long the signal stays on.
    self.assertEqual(self.feed(tuner, 300, 60, 99, True), 18)

  def test_busy_or_limited_alone_is_no_warning(self):
    self.assertEqual(self.feed(self.tuner(), 9, 60, 99, False), 16)
    self.assertEqual(self.feed(self.tuner(), 9, 60, 70, True), 16)

  def test_one_late_second_is_enough(self):
    tuner = self.tuner()
    self.feed(tuner, 2, 60, 80, False)
    self.assertGreater(self.feed(tuner, 1, 50, 99, True), 16)

  def test_no_power_when_power_is_not_the_problem(self):
    tuner = self.tuner()
    self.feed(tuner, 1, 60, 99, True)
    self.assertEqual(self.feed(tuner, 60, 45, 60, False), 16)

  def test_no_power_when_the_chip_does_not_use_it(self):
    # The CPU holds the game back: the GPU looks busy, the TDP is not used up.
    for limited in (False, None):
      self.assertEqual(self.feed(self.tuner(), 60, 50, 95, limited, 12), 16)
    tuner = self.tuner()
    for _ in range(60):  # nearly all of it used
      self.feed(tuner, 1, 50, 95, False, tuner.tdp - 1)
    self.assertEqual(tuner.tdp, 25)
    self.assertEqual(self.feed(self.tuner(), 60, 50, 99, True, 12), 25)

  def test_power_again_once_the_chip_uses_it(self):
    tuner = self.tuner()
    self.feed(tuner, 60, 50, 95, False, 12)
    self.assertGreater(self.feed(tuner, 3, 50, 99, True, 16), 16)

  def test_a_signal_never_seen_is_not_trusted(self):
    self.assertEqual(self.feed(self.tuner(), 60, 45, 60, False), 25)

  def test_a_failed_try_is_undone_even_then(self):
    tuner = self.tuner()
    self.feed(tuner, 1, 60, 99, True)
    self.feed(tuner, 11, 60, 80, False)
    self.assertEqual(tuner.tdp, 15)
    self.assertEqual(self.feed(tuner, 5, 55, 80, False), 16)

  def test_works_without_the_signal(self):
    self.assertEqual(self.feed(self.tuner(), 60, 45, None, None), 25)


class FakeReader:
  fps = 60

  def __init__(self):
    self.stopped = False

  def start(self):
    pass

  def stop(self):
    self.stopped = True

  path = None
  without_hitch = None

  def clean_up(self, keep=None):
    pass

  def read(self):
    return self.fps


class AutotuneTests(unittest.IsolatedAsyncioTestCase):
  async def asyncSetUp(self):
    self.applied = []
    self.tdp_control = True
    set_setting(claw_autotune.SETTINGS_KEY, {})
    set_setting(claw_features.SETTINGS_KEY, {})
    self.autotune = claw_autotune.Autotune()
    for patcher in (
      mock.patch.object(claw_autotune, 'FpsReader', FakeReader),
      mock.patch.object(claw_features, 'is_supported', lambda: True),
      mock.patch.object(advanced_options, 'tdp_control_enabled', lambda: self.tdp_control),
      mock.patch.object(cpu_utils, 'claw_tdp_range', lambda: (8, 35)),
      mock.patch.object(cpu_utils, 'clamp_tdp_for_device', lambda tdp: max(8, min(35, int(tdp)))),
      mock.patch.object(cpu_utils, 'set_tdp', self.applied.append),
      mock.patch.object(plugin_utils, 'set_tdp', self.applied.append),
      mock.patch.object(plugin_utils, 'autotune', self.autotune),
      mock.patch.object(claw_features, 'autotune', self.autotune),
    ):
      patcher.start()
      self.addCleanup(patcher.stop)

  async def asyncTearDown(self):
    self.autotune.requested_tdp = None
    self.autotune.stop()

  def request(self, tdp):
    plugin_utils.set_tdp_for_tdp_profile({'tdp': tdp})

  def play(self, seconds):
    for _ in range(seconds):
      self.autotune.step()

  async def test_does_nothing_when_off(self):
    self.request(25)
    self.autotune.set_game('123')
    self.assertIsNone(self.autotune.tuner)
    self.request(20)
    self.assertEqual(self.applied, [25, 20])

  async def test_polling_keeps_the_tuned_tdp(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.play(800)
    self.request(25)
    self.assertEqual(self.applied[-1], 8)

  async def test_game_exit_restores_the_slider(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.play(800)
    reader = self.autotune.reader
    self.autotune.set_game('default')
    self.assertEqual(self.applied[-1], 25)
    self.assertTrue(reader.stopped)

  async def test_new_slider_value_is_a_new_ceiling(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.play(800)
    self.request(15)
    self.assertEqual(self.applied[-1], 15)
    self.assertTrue(self.autotune.learning())

  async def test_result_is_remembered_per_ceiling(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.play(800)
    self.autotune.set_game('default')
    self.autotune.set_game('123')
    self.assertEqual((self.autotune.tuner.tdp, self.autotune.learning()), (8, False))
    self.request(20)
    self.assertTrue(self.autotune.learning())
    self.request(25)
    self.assertFalse(self.autotune.learning())
    self.autotune.set_game('456')
    self.assertTrue(self.autotune.learning())

  async def test_launcher_results_are_not_remembered(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('2240841207', 'Heroic Games Launcher')
    self.play(800)
    self.assertEqual(self.applied[-1], 8)
    self.autotune.set_game('default')
    self.autotune.set_game('2240841207', 'Heroic Games Launcher')
    self.assertTrue(self.autotune.learning())

  async def test_stops_when_tdp_control_is_turned_off(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.tdp_control = False
    self.play(1)
    self.assertIsNone(self.autotune.tuner)

  async def test_starts_when_tdp_control_comes_back(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.tdp_control = False
    self.play(1)
    self.tdp_control = True
    self.request(25)
    self.assertIsNotNone(self.autotune.tuner)

  async def test_lost_frame_rate_gives_the_ceiling_back(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.play(300)
    self.assertEqual(self.applied[-1], 8)
    self.autotune.reader.fps = None
    self.play(claw_autotune.BLIND_S)
    self.assertEqual(self.applied[-1], 25)
    state = self.autotune.get_state()
    self.assertEqual((state['tdp'], state['fps']), (25, None))
    self.request(25)
    self.assertEqual(self.applied[-1], 25)
    self.autotune.reader.fps = 60
    self.play(1)
    self.assertEqual(self.applied[-1], 8)

  async def test_ceiling_is_not_saved_as_a_result(self):
    claw_autotune._save_tdp('123', 25, 12)
    self.assertEqual(claw_autotune._saved_tdp('123', 25), 12)
    claw_autotune._save_tdp('123', 25, None)
    self.assertIsNone(claw_autotune._saved_tdp('123', 25))

  async def test_damaged_settings_do_not_stop_it(self):
    for damaged in ({'results': {'123': 5}, 'targets': 3}, {'results': [], 'targets': {'123': 'x'}}):
      set_setting(claw_autotune.SETTINGS_KEY, {'enabled': True, **damaged})
      self.request(25)
      self.autotune.set_game('123')
      self.assertIsNotNone(self.autotune.tuner)
      self.assertTrue(self.autotune.set_target('123', 60))
      self.autotune.set_game('default')

  async def test_shutdown_is_final(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    with mock.patch.object(claw_autotune.asyncio, 'sleep', mock.AsyncMock()):
      await self.autotune.shutdown()
    self.request(25)
    self.assertIsNone(self.autotune.tuner)

  async def test_no_bursts_while_learning(self):
    claw_features.update_settings(burstEnabled=True, burstLimit=37)
    self.assertEqual(claw_features.burst_limit_for(20), 37)
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.assertEqual(claw_features.burst_limit_for(20), 20)
    self.play(800)
    self.assertEqual(claw_features.burst_limit_for(20), 37)

  async def test_target_is_saved_per_game(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_target('123', 60)  # no game: nothing to set it for
    self.autotune.set_game('123')
    self.assertIsNone(self.autotune.get_state()['target'])
    self.assertFalse(self.autotune.set_target('456', 60))  # the panel was behind
    self.autotune.set_target('123', 500)
    self.assertEqual(self.autotune.get_state()['target'], 120)
    self.autotune.set_target('123', 50)
    self.assertEqual((self.autotune.tuner.phase, self.autotune.tuner.target), (TARGET, 50))
    self.play(800)
    self.assertEqual(self.applied[-1], 8)
    self.assertNotIn('results', claw_autotune._settings())
    self.autotune.set_game('456')
    self.assertEqual(self.autotune.tuner.phase, COMPARE)
    self.autotune.set_game('123')
    self.assertEqual(self.autotune.tuner.phase, TARGET)
    self.autotune.set_target('123', None)
    self.assertEqual((self.autotune.tuner.phase, self.applied[-1]), (COMPARE, 25))

  async def test_a_stuck_frame_does_not_raise_the_target_tdp(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.autotune.set_target('123', 60)
    reader = self.autotune.reader
    reader.fps = 90
    self.play(20)
    before = self.applied[-1]
    self.assertLess(before, 25)
    reader.fps = 60
    self.play(6)
    reader.fps, reader.without_hitch = 54, 60
    self.play(claw_autotune.MAX_HITCHES)
    self.assertEqual(self.applied[-1], before)
    self.play(10)  # no longer a single hitch
    self.assertGreater(self.applied[-1], before)

  async def test_a_game_that_keeps_stuttering_is_judged(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.autotune.set_target('123', 60)
    reader = self.autotune.reader
    reader.fps = 90
    self.play(20)
    before = self.applied[-1]
    for _ in range(20):
      reader.fps, reader.without_hitch = 54, 60
      self.play(1)
      reader.fps, reader.without_hitch = 60, None
      self.play(1)
    self.assertGreater(self.applied[-1], before)

  async def test_a_power_limit_at_any_clock_hides_unused_power(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.autotune.set_target('123', 60)
    self.autotune.reader.fps = 90
    self.play(20)
    self.autotune.reader.fps = 50
    self.autotune.power = mock.Mock(read=lambda: 5)
    self.autotune.gpu = mock.Mock(read=lambda: (95, None), flagged=False)
    self.play(6)
    before = self.applied[-1]
    self.assertLess(before, 25)
    self.play(30)
    self.assertEqual(self.applied[-1], before)
    self.autotune.gpu.flagged = True
    self.play(9)
    self.assertGreater(self.applied[-1], before)

  async def test_a_slow_second_with_a_stuck_frame_still_raises(self):
    self.request(25)
    self.autotune.set_enabled(True)
    self.autotune.set_game('123')
    self.autotune.set_target('123', 60)
    reader = self.autotune.reader
    reader.fps = 90
    self.play(20)
    before = self.applied[-1]
    self.assertLess(before, 25)
    reader.fps = 60
    self.play(6)
    reader.fps, reader.without_hitch = 48, 52
    self.play(4)
    self.assertGreater(self.applied[-1], before)

  async def test_loop_runs_and_ends(self):
    with mock.patch.object(claw_autotune, 'SAMPLE_S', 0):
      self.request(25)
      self.autotune.set_enabled(True)
      self.autotune.set_game('123')
      task = self.autotune.task
      for _ in range(800):
        await asyncio.sleep(0)
      self.assertEqual(self.autotune.tuner.phase, HOLD)
      self.autotune.set_enabled(False)
      await asyncio.wait([task])
    self.assertEqual(self.applied[-1], 25)


HEADER = 'os,cpu,gpu,ram,kernel,driver,cpuscheduler\nBazzite,CPU,GPU,1,7,Mesa,none\nfps,frametime,cpu_load\n'


class ControlTests(unittest.TestCase):
  def test_message_reaches_a_real_queue(self):
    libc = ctypes.CDLL(None, use_errno=True)
    key = 0x5d7d0000 | (os.getpid() & 0xffff)
    with mock.patch.object(claw_fps, 'QUEUE_KEY', key):
      self.assertFalse(claw_fps._send_to_queue(claw_fps.START))
      queue = libc.msgget(key, 0o1600)
      if queue == -1:
        self.skipTest('no message queues here')
      try:
        self.assertTrue(claw_fps._send(claw_fps.STOP))
        buffer = ctypes.create_string_buffer(1024)
        self.assertEqual(libc.msgrcv(queue, buffer, ctypes.c_size_t(1016), ctypes.c_long(2), 0o4000), 75)
        self.assertEqual(buffer.raw[:18], bytes([2] + 7 * [0] + [1, 0, 0, 0, 1, 0, 0, 0] + [0, claw_fps.STOP]))
        self.assertEqual(buffer.raw[18:83], bytes(65))
      finally:
        libc.msgctl(queue, 0, None)

  def test_falls_back_to_the_socket(self):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
      name = f'\0sdtdp-test-{os.getpid()}'
      server.bind(name)
      server.listen(1)
      with mock.patch.object(claw_fps, 'CONTROL_SOCKET', name), \
           mock.patch.object(claw_fps, '_send_to_queue', lambda action: False):
        self.assertTrue(claw_fps._send(claw_fps.START))
      client, _ = server.accept()
      with client:
        self.assertEqual(client.recv(64), b':logging=1;')


class FpsReaderTests(unittest.TestCase):
  def setUp(self):
    self.home = tempfile.mkdtemp(prefix='sdtdp-fps-')
    self.addCleanup(shutil.rmtree, self.home, True)
    self.sent = []
    patcher = mock.patch.object(claw_fps, '_send', self.sent.append)
    patcher.start()
    self.addCleanup(patcher.stop)

  def log(self, name, text, age=0):
    path = os.path.join(self.home, name)
    with open(path, 'a') as file:
      file.write(text)
    if age:
      stamp = os.path.getmtime(path) - age
      os.utime(path, (stamp, stamp))
    return path

  def test_averages_new_frames_and_cleans_up(self):
    old = self.log('mangoapp_2026-01-01_00-00-00.csv', HEADER, age=100)
    reader = claw_fps.FpsReader(self.home)
    reader.start()
    self.assertEqual(self.sent, [claw_fps.START])
    self.assertIsNone(reader.read())
    new = self.log('mangoapp_2026-01-02_00-00-00.csv', HEADER + '100,10,1\n50,20,1\n33')
    self.assertAlmostEqual(reader.read(), 2000 / 30)
    self.log(os.path.basename(new), '.3,30,1\n')
    self.assertAlmostEqual(reader.read(), 1000 / 30)
    self.assertIsNone(reader.read())
    reader.stop()
    self.log('mangoapp_2026-01-02_00-00-00_summary.csv', 'x')  # written late
    next_game = self.log('mangoapp_2026-01-03_00-00-00.csv', HEADER)
    reader.clean_up()
    self.assertEqual(self.sent[-1], claw_fps.STOP)
    self.assertCountEqual(os.listdir(self.home), [os.path.basename(path) for path in (old, next_game)])

  def test_tells_a_stuck_frame_from_a_slow_second(self):
    rate = claw_fps.FpsReader._rate_without_hitch
    self.assertIsNone(rate([16.7] * 60))
    self.assertAlmostEqual(rate([16.7] * 55 + [90]), 1000 / 16.7)
    self.assertIsNone(rate([16.7] * 30 + [90] * 5))
    self.assertIsNone(rate([22] * 45))
    self.assertIsNone(rate([300, 320, 280]))

  def test_does_not_trust_the_file(self):
    reader = claw_fps.FpsReader(self.home)
    reader.start()
    path = os.path.join(self.home, 'mangoapp_2026-01-02_00-00-00.csv')
    secret = self.log('secret', '100,10,1\n')
    os.mkfifo(path)
    self.assertIsNone(reader.read())  # would block for ever
    os.remove(path)
    os.symlink(secret, path)
    self.assertIsNone(reader.read())
    os.remove(path)
    with open(path, 'wb') as file:
      file.truncate(100_000_000)
    self.assertIsNone(reader.read())
    self.assertEqual(reader._position, claw_fps.MAX_READ_BYTES)
    os.remove(path)
    self.log(os.path.basename(path), '1,inf,1\n1,nan,1\n1,-5,1\n')
    reader._position = 0
    self.assertIsNone(reader.read())
    reader.stop()
    self.assertEqual(os.listdir(self.home), ['secret'])

  def test_takes_its_log_back_after_a_crash(self):
    killed = claw_fps.FpsReader(self.home)
    killed.start()
    self.log('mangoapp_2026-01-02_00-00-00.csv', HEADER + '100,10,1\n')
    killed.read()
    reader = claw_fps.FpsReader(self.home)
    reader.start()
    self.assertEqual(self.sent[-1], claw_fps.STOP)
    self.assertEqual(os.listdir(self.home), [])
    reader.read()
    self.assertEqual(self.sent[-1], claw_fps.START)
    self.log('mangoapp_2026-01-02_00-00-09.csv', HEADER + '100,10,1\n')
    self.assertAlmostEqual(reader.read(), 100)

  def test_removes_a_summary_left_by_the_last_run(self):
    set_setting(claw_fps.LOG_SETTING, os.path.join(self.home, 'mangoapp_2026-01-02_00-00-00.csv'))
    self.log('mangoapp_2026-01-02_00-00-00_summary.csv', 'x')
    reader = claw_fps.FpsReader(self.home)
    reader.start()
    self.assertEqual(self.sent, [claw_fps.START])
    reader.stop()
    self.assertEqual(os.listdir(self.home), [])

  def test_ignores_a_damaged_log_setting(self):
    for damaged in ([], {}, 5, '/etc/passwd'):
      set_setting(claw_fps.LOG_SETTING, damaged)
      reader = claw_fps.FpsReader(self.home)
      reader.start()
      self.assertEqual(reader._own, set())

  def test_leaves_someone_elses_log_alone(self):
    path = self.log('mangoapp_2026-01-02_00-00-00.csv', HEADER + '100,10,1\n')
    reader = claw_fps.FpsReader(self.home)
    reader.start()
    self.log(os.path.basename(path), '50,20,1\n')
    self.assertAlmostEqual(reader.read(), 50)
    reader.stop()
    self.assertEqual(self.sent, [])
    self.assertTrue(os.path.exists(path))

  def test_starts_a_new_file_when_large(self):
    reader = claw_fps.FpsReader(self.home)
    reader.start()
    first = self.log('mangoapp_2026-01-02_00-00-00.csv', HEADER + '100,10,1\n')
    with mock.patch.object(claw_fps, 'MAX_LOG_BYTES', 10):
      self.assertAlmostEqual(reader.read(), 100)
    self.assertEqual(self.sent[-1], claw_fps.STOP)
    self.assertIsNone(reader.read())
    self.assertEqual(self.sent[-1], claw_fps.START)
    self.log('mangoapp_2026-01-02_00-00-05.csv', HEADER + '50,20,1\n')
    self.assertAlmostEqual(reader.read(), 50)
    self.assertFalse(os.path.exists(first))

  def test_asks_again_when_the_log_stops(self):
    reader = claw_fps.FpsReader(self.home)
    reader.start()
    path = self.log('mangoapp_2026-01-02_00-00-00.csv', HEADER + '100,10,1\n')
    reader.read()
    reader._last_rows -= claw_fps.RETRY_S + 1
    reader.read()
    reader.read()
    self.assertEqual(self.sent, [claw_fps.START, claw_fps.STOP, claw_fps.START])
    reader.stop()
    self.assertFalse(os.path.exists(path))


if __name__ == '__main__':
  unittest.main()
