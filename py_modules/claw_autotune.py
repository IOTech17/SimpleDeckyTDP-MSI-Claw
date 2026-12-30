"""Autotune for the MSI Claw 8 EX AI+: the lowest TDP that keeps nearly the same
frame rate in the running game.

The TDP slider is the ceiling. For each game:
  measure  at the ceiling, the median of three windows is the most it gives;
  lower    step down while the frame rate stays within KEEP of that. The first
           miss is measured again; a second goes back to the last TDP that held;
  hold     watch. Below the line for two windows: +1 W. A lasting change of
           scene, or RESCAN_S on the clock: measure again.
Windows that look like a loading screen, a menu or a pause are skipped.

It never writes power limits itself. The plugin's normal TDP path asks
effective_tdp() which value to apply, so polling, resume, the burst limit and
the conflict warnings keep working, and turning Autotune off or closing the
game puts the slider's TDP back.

The method and its constants are adapted from ClawDeck
(py_modules/clawdeck/autotune.py at commit 07918cc), MIT License, Copyright (c)
2026 IHulkSmashI and ClawDeck contributors. See THIRD_PARTY_NOTICES.md. Left
out here: its CPU and GPU clock changes, which the plugin's own CPU settings
already cover.
"""
import asyncio
import statistics
import time

import decky_plugin
from claw_fps import FpsReader
from plugin_settings import get_saved_settings, set_setting

SETTINGS_KEY = 'clawAutotune'
NO_GAME = 'default'

SAMPLE_S = 1.0
SETTLE_SAMPLES = 2       # dropped after each TDP change
WINDOW = 10              # samples behind every decision
MEASURE_WINDOWS = 3
KEEP_PCT = 5             # stay within this share of the most ...
KEEP_FPS = 2.0           # ... or within this many fps, whichever is more
BIG_STEP_W = 3           # step while clearly above the line on a flat curve
FLAT_FPS_PER_W = 0.2     # a step that cost at most this per watt is flat
STEEP_FPS_PER_W = 1.0    # near the line, a watt that costs more is not worth it
SHIFT = 0.15             # a lasting change this large is a new scene
RESCAN_S = 1200
USUAL_LOW, USUAL_HIGH = 0.35, 2.5  # outside this share of the usual: not gameplay
DIP = 0.4                # a second below this share of its window: a load hitch
MAX_SKIPS = 3            # this many odd windows in a row are the game now

MEASURE, LOWER, HOLD = 'measure', 'lower', 'hold'


class Tuner:
  """The search itself. Feed it one frame rate per second; read `tdp`."""

  def __init__(self, floor, ceiling, saved=None, clock=time.monotonic):
    self.floor = floor
    self.ceiling = max(floor, ceiling)
    self.clock = clock
    self.fps = None        # average of the last window
    self.found = None      # {'tdp', 'fps', 'maxFps'} once a search has finished
    if saved:
      self.tdp = min(self.ceiling, max(floor, saved['tdp']))
      self.max_fps = saved['maxFps']
      self.usual_fps = saved['fps']
      self.found = dict(saved)
      self._enter(HOLD)
      self.measured_at = clock()
    else:
      self.max_fps = self.usual_fps = None
      self.restart()

  def _enter(self, phase):
    self.phase = phase
    self.misses = 0
    self.skips = 0
    self.settle()

  def settle(self):
    self.window = []
    self.settling = SETTLE_SAMPLES

  def restart(self):
    self.tdp = self.ceiling
    self.runs = []
    self.last_good = None  # (tdp, fps) of the last TDP that held the line
    self.fine = False      # a big step went too far: 1 W steps from here
    self.measured_at = None
    self._enter(MEASURE)

  @property
  def learning(self):
    return self.phase != HOLD

  @property
  def margin(self):
    return max(self.max_fps * KEEP_PCT / 100, KEEP_FPS)

  @property
  def line(self):
    return self.max_fps - self.margin

  def _set_tdp(self, tdp):
    self.tdp = tdp
    self.settle()

  def _finish(self, fps):
    self.usual_fps = fps
    self.found = {'tdp': self.tdp, 'fps': round(fps, 1), 'maxFps': round(self.max_fps, 1)}
    self._enter(HOLD)

  def add(self, fps):
    if self.settling > 0:
      self.settling -= 1
      return
    self.window.append(fps)
    if len(self.window) < WINDOW:
      return
    average = sum(self.window) / len(self.window)
    lowest = min(self.window)
    self.window = []
    if self._not_gameplay(average, lowest):
      return
    self.fps = average
    {MEASURE: self._measure, LOWER: self._lower, HOLD: self._hold}[self.phase](average)

  def _not_gameplay(self, average, lowest):
    usual = self.usual_fps
    unusual = bool(usual) and not usual * USUAL_LOW <= average <= usual * USUAL_HIGH
    if (unusual or lowest < average * DIP) and self.skips + 1 < MAX_SKIPS:
      self.skips += 1
      return True
    self.skips = 0
    return False

  def _measure(self, fps):
    self.runs.append(fps)
    if len(self.runs) < MEASURE_WINDOWS:
      return
    self.max_fps = self.usual_fps = statistics.median(self.runs)
    self.measured_at = self.clock()
    self._enter(LOWER)
    self._step_down(self.max_fps)

  def _step_down(self, fps):
    """The current TDP holds the line: remember it and try a lower one."""
    previous, self.last_good = self.last_good, (self.tdp, fps)
    self.usual_fps = fps
    self.misses = 0
    cost = self._cost(previous, fps)
    near_line = fps < self.line + self.margin / 2
    if self.tdp <= self.floor:
      return self._finish(fps)
    if cost is not None and previous[0] - self.tdp == 1 and cost > STEEP_FPS_PER_W \
        and fps < self.line + self.margin:
      return self._finish(fps)
    big = not self.fine and not near_line and (cost is None or cost <= FLAT_FPS_PER_W)
    self._set_tdp(max(self.floor, self.tdp - (BIG_STEP_W if big else 1)))

  def _cost(self, previous, fps):
    """Frames lost per watt since the last TDP that held, or None."""
    if not previous or previous[0] <= self.tdp:
      return None
    return max(0.0, previous[1] - fps) / (previous[0] - self.tdp)

  def _lower(self, fps):
    cost = self._cost(self.last_good, fps)
    flat = cost is not None and cost <= FLAT_FPS_PER_W
    if fps >= self.line or (flat and fps >= self.line - self.margin / 2):
      return self._step_down(fps)
    self.misses += 1
    if self.misses < 2:
      return
    good_tdp, good_fps = self.last_good
    if good_tdp - self.tdp > 1:
      # A big step went too far: go on from the last good TDP in 1 W steps.
      self.fine = True
      self.misses = 0
      self._set_tdp(good_tdp - 1)
      return
    self.tdp = good_tdp
    self._finish(good_fps)

  def _hold(self, fps):
    if self.clock() - self.measured_at >= RESCAN_S:
      return self.restart()
    shifted = abs(fps - self.usual_fps) >= SHIFT * self.usual_fps
    if not shifted and fps >= self.line:
      self.misses = 0
      return
    self.misses += 1
    if self.misses < 2:
      return
    if shifted:
      return self.restart()
    self.misses = 0
    if self.tdp < self.ceiling:
      self._set_tdp(self.tdp + 1)
      self.found = {**self.found, 'tdp': self.tdp}


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
def _settings():
  value = get_saved_settings().get(SETTINGS_KEY)
  return dict(value) if isinstance(value, dict) else {}


def is_enabled():
  return _settings().get('enabled') is True


def _saved_result(game_id, ceiling):
  games = _settings().get('games')
  result = games.get(game_id, {}).get(str(ceiling)) if isinstance(games, dict) else None
  if isinstance(result, dict) and all(isinstance(result.get(key), (int, float)) and result[key] > 0
                                      for key in ('tdp', 'fps', 'maxFps')):
    return result
  return None


def _save_result(game_id, ceiling, result):
  """Results are kept per game and ceiling, so battery and charger TDPs do not
  overwrite each other."""
  settings = _settings()
  games = settings.get('games') if isinstance(settings.get('games'), dict) else {}
  games = {**games, game_id: {**games.get(game_id, {}), str(ceiling): result}}
  set_setting(SETTINGS_KEY, {**settings, 'games': games})


# ---------------------------------------------------------------------------
# The running game
# ---------------------------------------------------------------------------
class Autotune:
  def __init__(self):
    self.game_id = NO_GAME
    self.requested_tdp = None  # what the slider or profile asks for
    self.tuner = None
    self.reader = None
    self.task = None
    self._saved = None

  def _allowed(self):
    import advanced_options
    import claw_features
    return claw_features.is_supported() and is_enabled() and bool(advanced_options.tdp_control_enabled())

  def effective_tdp(self, requested):
    """The TDP to apply for a requested one. A new request is a new ceiling."""
    if requested != self.requested_tdp:
      self.requested_tdp = requested
      if self.tuner:
        self._new_tuner()
    return self.tuner.tdp if self.tuner else requested

  def learning(self):
    return bool(self.tuner and self.tuner.learning)

  def _new_tuner(self):
    import cpu_utils
    floor = cpu_utils.claw_tdp_range()[0]
    ceiling = cpu_utils.clamp_tdp_for_device(self.requested_tdp)
    self._saved = _saved_result(self.game_id, ceiling)
    self.tuner = Tuner(floor, ceiling, self._saved)

  def _apply(self):
    import cpu_utils
    if self.requested_tdp is not None:
      cpu_utils.set_tdp(self.effective_tdp(self.requested_tdp))

  def update(self):
    """Start or stop to match the settings and the running game."""
    wanted = self.game_id != NO_GAME and self.requested_tdp is not None and self._allowed()
    if wanted and not self.tuner:
      self._new_tuner()
      self.reader = FpsReader()
      self.reader.start()
      self.task = asyncio.get_running_loop().create_task(self._loop())
      self._apply()
      decky_plugin.logger.info(f'{__name__} started, ceiling {self.tuner.ceiling} W')
    elif not wanted and self.tuner:
      self.stop()

  def stop(self, apply=True):
    if not self.tuner:
      return
    self.tuner = None
    if self.task:
      self.task.cancel()
      self.task = None
    self.reader.stop()
    self.reader = None
    if apply:
      self._apply()
    decky_plugin.logger.info(f'{__name__} stopped')

  def set_game(self, game_id):
    game_id = str(game_id or NO_GAME)
    if game_id != self.game_id:
      self.stop()
      self.game_id = game_id
    self.update()

  def set_enabled(self, enabled):
    set_setting(SETTINGS_KEY, {**_settings(), 'enabled': bool(enabled)})
    self.update()

  def measure_again(self):
    if self.tuner:
      self.tuner.restart()
      self._apply()

  def resumed(self):
    """Frame rates from around a sleep say nothing about the game."""
    if self.tuner:
      self.tuner.settle()

  async def _loop(self):
    while True:
      await asyncio.sleep(SAMPLE_S)
      try:
        self.step()
      except Exception as e:
        decky_plugin.logger.error(f'{__name__} step {e}')

  def step(self):
    if not self._allowed():
      return self.stop()
    fps = self.reader.read()
    if fps is None:
      return
    tuner = self.tuner
    before = (tuner.tdp, tuner.learning)
    tuner.add(fps)
    if (tuner.tdp, tuner.learning) != before:
      decky_plugin.logger.info(f'{__name__} {tuner.phase}: {tuner.tdp} W, {tuner.fps:.0f} fps')
      self._apply()
    if tuner.found and tuner.found != self._saved and not tuner.learning:
      self._saved = dict(tuner.found)
      _save_result(self.game_id, tuner.ceiling, self._saved)

  def get_state(self):
    tuner = self.tuner
    state = {'enabled': is_enabled(), 'running': bool(tuner)}
    if tuner:
      state.update({
        'phase': tuner.phase,
        'tdp': tuner.tdp,
        'ceiling': tuner.ceiling,
        'fps': round(tuner.fps) if tuner.fps else None,
        'maxFps': round(tuner.max_fps) if tuner.max_fps else None,
      })
    return state


autotune = Autotune()
