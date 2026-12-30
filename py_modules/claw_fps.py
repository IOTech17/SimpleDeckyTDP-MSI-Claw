"""Frame rate of the running game, from Steam's performance overlay.

In Game Mode gamescope sends every frame of the focused game to mangoapp, even
when the overlay is hidden. mangoapp writes one row per frame to
~/mangoapp_<date>.csv while logging is on, and logging is switched through its
control socket. Protocol and file format: MangoHud src/control.cpp and
src/logging.cpp.

Only files that appeared after this module turned logging on are deleted. A log
someone else is already writing is read and left alone.

With frame generation the rate includes generated frames.
"""
import glob
import os
import socket
import time

import decky_plugin

CONTROL_SOCKET = '\0mangohud'
SOCKET_TIMEOUT_S = 0.5
# No new frames for this long: ask again (mangoapp restarted, or Steam reloaded
# its configuration, which stops the log).
RETRY_S = 20
# Written this recently, a log that was there before us is someone else's.
ACTIVE_S = 3
# mangoapp also keeps every row in memory until its log stops, so start a new
# file now and then.
MAX_LOG_BYTES = 5_000_000
CLEAN_UP_S = 3


def _send(command):
  """Send one control command. Returns False when mangoapp is not running."""
  try:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
      client.settimeout(SOCKET_TIMEOUT_S)
      client.connect(CONTROL_SOCKET)
      client.sendall(command)
    return True
  except OSError:
    return False


class FpsReader:
  def __init__(self, directory=None):
    self.directory = directory or decky_plugin.DECKY_USER_HOME
    self._before = set()
    self._finished = set()
    self._own = set()  # logs that appeared after we turned logging on
    self._owned = False
    self._path = None
    self._position = 0
    self._last_rows = 0.0
    self._restart = False

  def _logs(self):
    return [path for path in glob.glob(os.path.join(self.directory, 'mangoapp_*.csv'))
            if not path.endswith('_summary.csv')]

  def _is_active(self, path):
    try:
      return time.time() - os.path.getmtime(path) < ACTIVE_S
    except OSError:
      return False

  def start(self):
    self._before = set(self._logs())
    self._last_rows = time.monotonic()
    foreign = [path for path in self._before if self._is_active(path)]
    if foreign:
      self._owned = False
      self._follow(foreign[0], at_end=True)
      return
    self._owned = True
    self._path = None
    _send(b':logging=1;')

  def stop(self):
    """Turn our log off. mangoapp writes a summary file a moment later, so call
    clean_up() again after CLEAN_UP_S."""
    if self._owned:
      self._find_log()
      _send(b':logging=0;')
      self.clean_up()
    self._owned = False
    self._path = None

  def clean_up(self, keep=None):
    """Delete the logs we turned on, and their summaries."""
    for log in self._own:
      if log == keep:
        continue
      for path in (log, log[:-len('.csv')] + '_summary.csv'):
        try:
          os.remove(path)
        except FileNotFoundError:
          pass
        except OSError as e:
          decky_plugin.logger.error(f'{__name__} could not delete {path}: {e}')

  def _follow(self, path, at_end=False):
    self._path = path
    try:
      self._position = os.path.getsize(path) if at_end else 0
    except OSError:
      self._position = 0

  def _find_log(self):
    candidates = [path for path in self._logs() if path not in self._before | self._finished]
    if not candidates:
      return
    self._own.update(candidates)
    newest = max(candidates)  # the name holds the start time
    if newest != self._path:
      self._follow(newest)
      self.clean_up(keep=newest)

  def read(self):
    """Average frame rate since the last call, or None without new frames."""
    if self._restart:
      self._restart = False
      _send(b':logging=1;')
    if self._owned:
      self._find_log()
    frametimes = self._read_frametimes() if self._path else []
    now = time.monotonic()
    if frametimes:
      self._last_rows = now
      if self._owned and self._position > MAX_LOG_BYTES:
        # Turned on again by the next read: file names have a resolution of
        # one second, so doing both now would reopen the same file.
        _send(b':logging=0;')
        self._finished.add(self._path)
        self._path = None
        self._restart = True
      return 1000 * len(frametimes) / sum(frametimes)
    if now - self._last_rows > RETRY_S:
      self._last_rows = now
      if self._owned:
        _send(b':logging=1;')  # ignored if it is already on
      else:
        self.start()
    return None

  def _read_frametimes(self):
    try:
      with open(self._path, 'rb') as file:
        file.seek(self._position)
        data = file.read()
    except OSError:
      return []
    end = data.rfind(b'\n') + 1  # the last row may be half written
    self._position += end
    frametimes = []
    for row in data[:end].decode('utf-8', 'replace').splitlines():
      columns = row.split(',')
      try:
        float(columns[0])
        frametime = float(columns[1])
      except (IndexError, ValueError):
        continue  # headers
      if frametime > 0:
        frametimes.append(frametime)
    return frametimes
