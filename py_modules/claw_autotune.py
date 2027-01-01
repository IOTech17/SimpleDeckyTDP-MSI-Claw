"""Autotune for the MSI Claw 8 EX AI+: the lowest TDP that keeps nearly the same
frame rate in the running game.

The TDP slider is the ceiling. A lower TDP is judged by a comparison: a window
at the ceiling, one at the lower TDP, one at the ceiling again. Frame rates
move far more with the scene than with a few watts (Severed Steel at a constant
20 W: 70 to 110 fps), so a comparison whose two ceiling windows disagree is
thrown away, and a game that stays too uneven keeps the best TDP that passed.

  compare  search between the floor and the ceiling;
  hold     keep the result, but compare that one TDP with the ceiling again now
           and then, sooner when the frame rate drops, and go up if it no longer
           passes: a menu or a capped cutscene says nothing about the game.
           Search again after RESCAN_S.

With a target frame rate, TargetTuner runs instead of that search: it moves the
TDP up and down between the floor and the slider's value to stay at the target.
A game capped at the target shows a shortage only once frames are late, so it
also watches the GPU: in a recorded game it was fully busy and held back by the
power limit 2 to 5 seconds before every drop.

It never writes power limits itself. The plugin's normal TDP path asks
effective_tdp() which value to apply, so polling, resume, the burst limit and
the conflict warnings keep working, and turning Autotune off or closing the
game puts the slider's TDP back.

The idea and the tolerances come from ClawDeck (py_modules/clawdeck/autotune.py
at commit 07918cc), MIT License, Copyright (c) 2026 IHulkSmashI and ClawDeck
contributors. See THIRD_PARTY_NOTICES.md. Left out here: its CPU and GPU clock
changes, which the plugin's own CPU settings already cover.
"""
import asyncio
import time

import claw_gpu
import decky_plugin
from claw_fps import CLEAN_UP_S, FpsReader
from plugin_settings import get_saved_settings, set_setting

SETTINGS_KEY = 'clawAutotune'
NO_GAME = 'default'

SAMPLE_S = 1.0
SETTLE_SAMPLES = 2       # dropped after each TDP change
WINDOW = 8               # samples on each side of a comparison
KEEP_PCT = 5             # stay within this share of the ceiling's rate ...
KEEP_FPS = 2.0           # ... or within this many fps, whichever is more
SAME_SCENE = 0.05        # ceiling windows further apart than this: scene changed
DIP = 0.4                # a second below this share of its window: a load hitch
FIRST_STEP_W = 3
MAX_VOID = 5             # comparisons thrown away in a row before giving up
DROP = 0.15              # a fall this large in hold is worth a check
MAX_RETAKES = 2          # windows taken again after a hitch, in a row
FIRST_CHECK_S = 45       # until the first check in hold, doubling each time
MAX_CHECK_S = 240
RESCAN_S = 1800
CEILING_RESCAN_S = 900   # when nothing below the ceiling passed

MAX_HITCHES = 2          # seconds with a stuck frame skipped ...
HITCH_CLEAR_S = 10       # ... until this many without one
BLIND_S = 10             # no frame rate for this long: back to the ceiling
RESUME_SAMPLES = 16      # ignored after a resume (see "Max TDP on Resume")
REPORT_S = 300           # between two summaries in the log

COMPARE, HOLD, TARGET = 'compare', 'hold', 'target'

# --- target frame rate ---
TARGET_RANGE = (30, 120)
TARGET_WINDOW = 3        # samples per decision, after the settling ones
TARGET_LOW = 0.97        # below this share of the target: more power
TARGET_HIGH = 1.04       # above it, the game is not capped there: less power
TDP_PER_FPS = 1.3        # TDP grows about this power of the frame rate
MAX_DOWN_W = 3           # per decision; going up has no limit
FIRST_PROBE_S = 10       # at the target this long: try 1 W less ...
MAX_PROBE_S = 120        # ... waiting twice as long after each failed try
LOADING = 0.6            # below this share: a load or a cutscene, not a scene
FAST_LOW = 0.95          # one second below this is enough to react
CAPPED = 1.01            # above this share the game is not capped at the target
WARN_BUSY = 97           # GPU at its limit: this busy (%) and slowed by the power limit
WARN_S = 2               # ... for this long: 1 W more before the rate falls
MAX_EXTRA_W = 2          # most power added that way
SPARE_BUSY = 90          # less busy than this and not slowed: power is not the problem
UNUSED_W = 2.5           # the chip uses this much less than its TDP: the same, whatever the GPU's load
SPARE_S = 3
PROBE_JUDGED_S = 15      # falling short this soon after a try: the try failed


class Tuner:
  """The search itself. Feed it one frame rate per second; read `tdp`."""

  def __init__(self, floor, ceiling, saved_tdp=None, clock=time.monotonic):
    self.floor = floor
    self.ceiling = max(floor, ceiling)
    self.clock = clock
    self.fps = None        # average of the last window
    self.finished = False  # a search has ended: `good` is a result
    self.checking = None   # the held TDP while it is compared again
    self.interval = FIRST_CHECK_S
    self.searched_at = clock()
    if saved_tdp:
      self.good = min(self.ceiling, max(floor, saved_tdp))
      self._hold()
    else:
      self.restart()

  def restart(self):
    """Search the whole range."""
    self.searched_at = self.clock()
    self.good = self.ceiling      # lowest TDP that passed
    self.bad = self.floor - 1     # highest TDP that failed
    self.checking = None
    self.finished = False
    self._compare(self.ceiling - FIRST_STEP_W)

  @property
  def learning(self):
    return self.phase != HOLD

  def settle(self, samples=SETTLE_SAMPLES):
    self.window = []
    self.retakes = 0
    self.settling = samples

  def _set_tdp(self, tdp):
    self.tdp = tdp
    self.settle()

  def _compare(self, candidate):
    self.phase = COMPARE
    self.voids = 0
    self.void_loss = 0     # what the candidate lost in those, added up
    self.reference = None  # rate of the last ceiling window
    self.trial = None      # rate of the candidate's window
    self.candidate = max(self.bad + 1, min(candidate, self.good))
    self._set_tdp(self.ceiling)
    if self.ceiling == self.floor:
      self._finish()

  def _hold(self):
    self.phase = HOLD
    self.held_since = self.clock()
    self.usual_fps = None       # the first window in hold
    self.drops = 0
    self._set_tdp(self.good)

  def _finish(self):
    self.checking = None
    self.interval = min(MAX_CHECK_S, 2 * self.interval) if self.finished else FIRST_CHECK_S
    self.finished = True
    self._hold()

  def add(self, fps, busy=None, limited=None, watts=None):
    if self.settling > 0:
      self.settling -= 1
      return
    self.window.append(fps)
    if len(self.window) < WINDOW:
      return
    average = sum(self.window) / len(self.window)
    hitch = min(self.window) < average * DIP
    self.window = []
    if hitch and self.retakes < MAX_RETAKES:
      self.retakes += 1
      return  # loading or a pause: take this window again
    self.retakes = 0      # a hitch every time: the TDP may be the cause
    self.fps = average
    if self.phase == HOLD:
      self._watch(average)
    else:
      self._judge(average)

  # --- compare ---------------------------------------------------------------
  def _judge(self, fps):
    if self.reference is None:
      self.reference = fps
      return self._set_tdp(self.candidate)
    if self.trial is None:
      self.trial = fps
      return self._set_tdp(self.ceiling)

    before, trial = self.reference, self.trial
    self.reference, self.trial = fps, None  # also opens the next comparison
    most = (before + fps) / 2
    if abs(before - fps) > SAME_SCENE * most:
      self.voids += 1
      self.void_loss += most - trial
      if self.voids >= MAX_VOID:
        # Too uneven for single comparisons. Keep what passed before, unless it
        # was clearly slower over all of them.
        slower = self.void_loss / self.voids > max(most * KEEP_PCT / 100, KEEP_FPS)
        if self.checking is not None and self.bad < self.checking and not slower:
          self.good = self.checking
        return self._finish()
      return self._set_tdp(self.candidate)
    self.voids = self.void_loss = 0
    if trial >= most - max(most * KEEP_PCT / 100, KEEP_FPS):
      self.good = self.candidate
    else:
      self.bad = self.candidate
    self._next()

  def _next(self):
    if self.good - self.bad <= 1:
      return self._finish()
    if self.bad < self.floor:
      self.candidate = max(self.floor, self.good - FIRST_STEP_W)
    else:
      self.candidate = (self.good + self.bad) // 2
    self._set_tdp(self.candidate)

  # --- hold ------------------------------------------------------------------
  def _watch(self, fps):
    held_for = self.clock() - self.held_since
    rescan = RESCAN_S if self.good < self.ceiling else CEILING_RESCAN_S
    if self.clock() - self.searched_at >= rescan:
      return self.restart()
    if self.good >= self.ceiling:
      return  # nothing below was good enough; the next search may find more
    if self.usual_fps is None:
      self.usual_fps = fps
    self.drops = self.drops + 1 if fps <= (1 - DROP) * self.usual_fps else 0
    if held_for >= self.interval or (held_for >= FIRST_CHECK_S and self.drops >= 2):
      # Does the held TDP still pass? If not, search between it and the ceiling.
      self.checking = self.good
      self.good, self.bad = self.ceiling, self.checking - 1
      self._compare(self.checking)


class TargetTuner:
  """The lowest TDP that reaches a target frame rate. Same use as Tuner.

  A game capped at the target shows no surplus when it has power to spare, so
  at the target it tries 1 W less now and then, and takes it back if the rate
  falls. The GPU's load says when not to try and when to add power early. That and
  the power really used say when more would not help: the CPU holds the game back."""

  phase = TARGET
  learning = True   # never done: no bursts on top of the TDP it chose
  finished = False  # nothing to save

  def __init__(self, floor, ceiling, target, clock=time.monotonic):
    self.floor = floor
    self.ceiling = max(floor, ceiling)
    self.clock = clock
    self.fps = None
    self.set_target(target)
    self.restart()

  def set_target(self, target):
    self.target = target
    self.steady = self.ceiling  # last TDP that reached the target
    self.probe_wait = FIRST_PROBE_S

  def restart(self):
    self.steady = self.ceiling
    self.loading = False
    self.probed_at = None
    self.probe_wait = FIRST_PROBE_S
    self.extra = 0             # watts added early and not taken back yet
    self.limited_s = 0         # seconds in a row with the GPU at its limit
    self.spare_s = 0           # seconds in a row with power to spare
    self.seen_limit = False    # the limit signal works on this system
    self.unused = False        # the chip leaves part of its TDP unused
    self._set_tdp(self.ceiling)

  def settle(self, samples=SETTLE_SAMPLES):
    self.window = []
    self.settling = samples
    if samples > SETTLE_SAMPLES:  # after a resume
      self.limited_s = self.spare_s = 0

  def _set_tdp(self, tdp):
    self.tdp = max(self.floor, min(self.ceiling, tdp))
    self.changed_at = self.clock()
    self.settle()

  def _watch_power(self, busy, limited, watts):
    known = busy is not None and limited is not None
    at_limit = known and limited and busy >= WARN_BUSY
    self.seen_limit = self.seen_limit or at_limit
    self.limited_s = self.limited_s + 1 if at_limit else 0
    self.unused = watts is not None and not limited and self.tdp - watts > UNUSED_W
    idle = known and not limited and busy < SPARE_BUSY
    self.spare_s = self.spare_s + 1 if idle or self.unused else 0

  def _probe_failed(self):
    """Was 1 W less tried just now? Then wait longer before the next try."""
    failed = self.probed_at is not None and self.clock() - self.probed_at <= PROBE_JUDGED_S
    if failed:
      self.probe_wait = min(MAX_PROBE_S, 2 * self.probe_wait)
    self.probed_at = None
    return failed

  def add(self, fps, busy=None, limited=None, watts=None):
    self._watch_power(busy, limited, watts)
    if self.settling > 0:
      self.settling -= 1
      return
    share = fps / self.target
    spare = (self.seen_limit or self.unused) and self.spare_s > 0
    if self.limited_s >= WARN_S and TARGET_LOW <= share <= CAPPED and not self.loading \
        and self.extra < MAX_EXTRA_W and self.tdp < self.ceiling:
      self.extra += 1
      self.limited_s = 0
      self._probe_failed()
      decky_plugin.logger.info(f'{__name__} GPU at its limit, {self.tdp + 1} W')
      return self._set_tdp(self.tdp + 1)
    self.window.append(fps)
    if LOADING <= share < FAST_LOW and not self.loading and not spare:
      self.window = [fps]
    elif len(self.window) < TARGET_WINDOW:
      return
    self.fps = sum(self.window) / len(self.window)
    self.window = []
    now = self.clock()
    share = self.fps / self.target
    if share < TARGET_LOW:
      self.loading = self.loading or share < LOADING
      probe_failed = self._probe_failed()
      if spare and self.spare_s >= SPARE_S:
        # A load, or the CPU: more power would not help. Only undo a try.
        if probe_failed:
          self._set_tdp(self.tdp + 1)
        return
      self.extra = 0
      if self.tdp < self.ceiling:
        needed = max(self.tdp + 1, self._needed(share))
        if needed > self.tdp + 1 and not self.loading:
          self.probe_wait = FIRST_PROBE_S  # a heavier scene: feel the way again
        self._set_tdp(needed)
      return
    if self.loading:
      # The load is over: go back instead of walking down from the ceiling.
      self.loading = False
      if self.steady < self.tdp:
        # Once: if it is not enough now, this was a heavier scene, not a load.
        back, self.steady = self.steady, self.tdp
        return self._set_tdp(back)
    self.steady = self.tdp
    if self.tdp <= self.floor:
      return
    elif share > TARGET_HIGH:
      self.probed_at = None
      self._set_tdp(min(self.tdp - 1, max(self.tdp - MAX_DOWN_W, self._needed(share))))
    elif now - self.changed_at >= self.probe_wait and self.limited_s == 0:
      if self.probed_at is not None:
        self.probe_wait = FIRST_PROBE_S  # the last try held
      self.probed_at = now
      self.extra = max(0, self.extra - 1)
      self._set_tdp(self.tdp - 1)

  def _needed(self, share):
    return round(self.tdp * max(share, 0.1) ** -TDP_PER_FPS)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
def _settings():
  value = get_saved_settings().get(SETTINGS_KEY)
  return dict(value) if isinstance(value, dict) else {}


def is_enabled():
  return _settings().get('enabled') is True


def get_target(game_id):
  """The game's target frame rate, or None to keep nearly the full rate."""
  targets = _settings().get('targets')
  target = targets.get(game_id) if isinstance(targets, dict) else None
  return target if isinstance(target, int) and target in range(TARGET_RANGE[0], TARGET_RANGE[1] + 1) else None


def _save_target(game_id, target):
  settings = _settings()
  targets = settings.get('targets')
  targets = dict(targets) if isinstance(targets, dict) else {}
  if target is None:
    targets.pop(game_id, None)
  else:
    targets[game_id] = target
  set_setting(SETTINGS_KEY, {**settings, 'targets': targets})


def _saved_tdp(game_id, ceiling):
  results = _settings().get('results')
  game = results.get(game_id) if isinstance(results, dict) else None
  tdp = game.get(str(ceiling)) if isinstance(game, dict) else None
  return tdp if isinstance(tdp, int) and 0 < tdp < ceiling else None


def _save_tdp(game_id, ceiling, tdp):
  """Save a result, or forget it with None. Results are kept per game and ceiling, so battery and charger TDPs do not
  overwrite each other."""
  settings = _settings()
  results = settings.get('results') if isinstance(settings.get('results'), dict) else {}
  game = dict(results.get(game_id) or {})
  game.pop(str(ceiling), None)
  if tdp is not None:
    game[str(ceiling)] = tdp
  set_setting(SETTINGS_KEY, {**settings, 'results': {**results, game_id: game}})


# ---------------------------------------------------------------------------
# The running game
# ---------------------------------------------------------------------------
# Steam only sees the launcher when a game is started from the launcher's own
# window, so every such game has the same id: do not remember a result for it.
LAUNCHERS = ('heroic', 'lutris', 'bottles', 'epic games', 'gog galaxy', 'battle.net', 'ea app',
             'ubisoft connect', 'nonsteamlaunchers', 'es-de', 'emulationstation')


def is_launcher(name):
  return str(name or '').lower().startswith(LAUNCHERS)


class _Report:
  """What happened since the last line in the log."""

  def __init__(self):
    self.samples = self.fps = self.tdp = self.reached = self.target = 0
    self.lowest = self.highest = None

  def add(self, fps, tuner):
    self.samples += 1
    self.fps += fps
    self.tdp += tuner.tdp
    self.lowest = min(self.lowest or tuner.tdp, tuner.tdp)
    self.highest = max(self.highest or tuner.tdp, tuner.tdp)
    self.target = tuner.target if tuner.phase == TARGET else 0
    self.reached += fps >= TARGET_LOW * self.target

  def __str__(self):
    if not self.samples:
      return 'No frame rate was measured'
    text = (f'Last {self.samples} s: {self.fps / self.samples:.0f} fps, '
            f'{self.tdp / self.samples:.1f} W on average, {self.lowest}-{self.highest} W')
    if self.target:
      text += f', {100 * self.reached / self.samples:.0f} % at the target of {self.target} fps'
    return text


class Autotune:
  def __init__(self):
    self.game_id = NO_GAME
    self.remember = True
    self.requested_tdp = None  # what the slider or profile asks for
    self.tuner = None
    self.reader = None
    self.gpu = None
    self.power = None
    self.task = None
    self._saved = None
    self._hitches = 0
    self._since_hitch = 0
    self._silent = 0           # samples without a frame rate
    self._report = None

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
    if not self.tuner and self.game_id != NO_GAME:
      self.update(apply=False)  # TDP control was off when the game started
    if not self.tuner:
      return requested
    return self.tuner.ceiling if self._silent >= BLIND_S else self.tuner.tdp

  def learning(self):
    return bool(self.tuner and self.tuner.learning)

  def _new_tuner(self):
    import cpu_utils
    floor = cpu_utils.claw_tdp_range()[0]
    ceiling = cpu_utils.clamp_tdp_for_device(self.requested_tdp)
    target = get_target(self.game_id)
    if target:
      self.tuner = TargetTuner(floor, ceiling, target)
      return
    self._saved = _saved_tdp(self.game_id, ceiling) if self.remember else None
    self.tuner = Tuner(floor, ceiling, self._saved)

  def _apply(self):
    import cpu_utils
    if self.requested_tdp is not None:
      cpu_utils.set_tdp(self.effective_tdp(self.requested_tdp))

  def update(self, apply=True):
    """Start or stop to match the settings and the running game."""
    wanted = self.game_id != NO_GAME and self.requested_tdp is not None and self._allowed()
    if wanted and not self.tuner:
      self._new_tuner()
      self._silent = 0
      self._report = _Report()
      self.reader = FpsReader()
      self.gpu = claw_gpu.LoadReader()
      self.power = claw_gpu.PowerReader()
      self.reader.start()
      self.task = asyncio.get_running_loop().create_task(self._loop())
      if apply:
        self._apply()
      decky_plugin.logger.info(f'{__name__} started, ceiling {self.tuner.ceiling} W')
    elif not wanted and self.tuner:
      self.stop()

  def stop(self):
    if not self.tuner:
      return
    self.tuner = None
    if self.task:
      self.task.cancel()
      self.task = None
    reader, self.reader = self.reader, None
    reader.stop()
    asyncio.get_running_loop().call_later(CLEAN_UP_S, self._clean_up, reader)
    import cpu_utils
    if self.requested_tdp is not None:
      cpu_utils.set_tdp(self.requested_tdp)
    decky_plugin.logger.info(f'{__name__} stopped. {self._report}')

  async def shutdown(self):
    """Stop for good; wait for the summary file so nothing is left behind."""
    self.game_id = NO_GAME  # a late TDP request must not start it again
    if self.tuner:
      reader = self.reader
      self.stop()
      await asyncio.sleep(1)
      reader.clean_up()

  def _clean_up(self, reader):
    # The next log can have the same name when it started in the same second.
    reader.clean_up(keep=self.reader.path if self.reader else None)

  def set_game(self, game_id, name=None):
    game_id = str(game_id or NO_GAME)
    if game_id != self.game_id:
      self.stop()
      self.game_id = game_id
      self.remember = not is_launcher(name)
    self.update()

  def set_enabled(self, enabled):
    set_setting(SETTINGS_KEY, {**_settings(), 'enabled': bool(enabled)})
    self.update()

  def set_target(self, game_id, target):
    """Set the running game's target frame rate; None turns it off. Refused when
    another game started while the panel was open."""
    if self.game_id == NO_GAME or str(game_id) != self.game_id:
      return False
    if target is not None:
      target = max(TARGET_RANGE[0], min(TARGET_RANGE[1], int(target)))
    _save_target(self.game_id, target)
    if self.tuner:
      if target and self.tuner.phase == TARGET:
        self.tuner.set_target(target)
      else:
        self._new_tuner()
        self._apply()
    return True

  def measure_again(self):
    if self.tuner:
      self.tuner.restart()
      self._apply()

  def resumed(self):
    """Frame rates from around a sleep say nothing about the game."""
    if self.tuner:
      self.tuner.settle(RESUME_SAMPLES)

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
    tuner = self.tuner
    if fps is None:
      self._silent += 1
      if self._silent == BLIND_S:
        decky_plugin.logger.info(f'{__name__} no frame rate, back to {tuner.ceiling} W')
        self._apply()
      return
    if self._silent >= BLIND_S:
      self._silent = 0
      decky_plugin.logger.info(f'{__name__} frame rate is back')
      tuner.settle()
      self._apply()
      return
    self._silent = 0
    self._report.add(fps, tuner)
    if self._report.samples >= REPORT_S:
      decky_plugin.logger.info(f'{__name__} {self._report}')
      self._report = _Report()
    before = (tuner.tdp, tuner.learning)
    busy, limited = self.gpu.read()
    watts = self.power.read()
    if self.gpu.flagged:
      watts = None  # short peaks can hit the limit while the mean stays below
    if self._is_hitch(fps, limited):
      return
    tuner.add(fps, busy, limited, watts)
    if (tuner.tdp, tuner.learning) != before:
      if tuner.learning != before[1]:
        decky_plugin.logger.info(f'{__name__} {tuner.phase}: {tuner.good} W of {tuner.ceiling} W')
      self._apply()
    if self.remember and tuner.finished and not tuner.learning and tuner.good != self._saved:
      # Not the ceiling itself: nothing was gained, so search again next time.
      result = tuner.good if tuner.good < tuner.ceiling else None
      if result != self._saved:
        self._saved = result
        _save_tdp(self.game_id, tuner.ceiling, result)

  def _is_hitch(self, fps, limited):
    """One stuck frame in a second that was fine otherwise: more power does not
    help, so a target does not react. A game that keeps stuttering is judged as
    usual: less power may be the cause."""
    tuner = self.tuner
    rest = self.reader.without_hitch
    hitch = tuner.phase == TARGET and not limited and rest is not None \
      and fps < TARGET_LOW * tuner.target <= rest
    self._since_hitch = 0 if hitch else self._since_hitch + 1
    if self._since_hitch >= HITCH_CLEAR_S:
      self._hitches = 0
    self._hitches += hitch
    return hitch and self._hitches <= MAX_HITCHES

  def get_state(self):
    tuner = self.tuner
    state = {
      'enabled': is_enabled(),
      'running': bool(tuner),
      'gameId': self.game_id,
      'target': get_target(self.game_id),
      'targetRange': TARGET_RANGE,
    }
    if tuner:
      blind = self._silent >= BLIND_S
      state.update({
        'phase': tuner.phase,
        'tdp': tuner.ceiling if blind else tuner.tdp,
        'ceiling': tuner.ceiling,
        'fps': round(tuner.fps) if tuner.fps and not blind else None,
      })
    return state


autotune = Autotune()
