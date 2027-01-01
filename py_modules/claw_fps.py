"""Frame rate of the running game, from Steam's performance overlay.

In Game Mode gamescope sends every frame of the focused game to mangoapp, even
when the overlay is hidden. mangoapp writes one row per frame to
~/mangoapp_<date>.csv while logging is on. Logging is switched through its
message queue, as mangohudctl does. Its control socket is only the fallback: it
goes deaf when mangoapp reads its configuration again. Protocol and file format:
MangoHud src/app/mangoapp_proto.h, src/control.cpp and src/logging.cpp.

The plugin runs as root and this directory belongs to the user, so nothing in
it is trusted: links, pipes and devices are not opened, and each read is limited.

Only files that appeared after this module turned logging on are deleted. A log
someone else is already writing is read and left alone.

With frame generation the rate includes generated frames.
"""
import glob
import os
import re
import socket
import stat
import statistics
import struct
import time

try:
  import ctypes
except ImportError:  # left out of some bundled Pythons
  ctypes = None  # type: ignore[assignment]

import decky_plugin
from plugin_settings import get_saved_settings, set_setting

START, STOP = 1, 2  # log_session in the message, logging=1 / logging=0 on the socket
QUEUE_KEY = -1      # mangoapp's own key: its ftok() names a file that does not exist
# mangoapp_ctrl_msgid1_v1: queue type 2, message type, version, no_display,
# log_session, log_session_name, reload_config. Zero means "no change".
CONTROL_MESSAGE = struct.Struct('=qIIBB64sB')
IPC_NOWAIT = 0o4000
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
MAX_READ_BYTES = 1_000_000
MAX_FRAMETIME_MS = 10_000
# A hitch: at most this many frames in a read, each this long.
HITCH_FRAMES = 2
HITCH_MS = 60
HITCH_RATIO = 3
# Our current log, so a plugin that was killed can take it back.
LOG_SETTING = 'clawFpsLog'


def _send_to_queue(action):
  if ctypes is None:
    return False
  try:
    libc = ctypes.CDLL(None, use_errno=True)
    queue = libc.msgget(ctypes.c_int(QUEUE_KEY), 0)  # never creates one
    if queue == -1:
      return False
    message = CONTROL_MESSAGE.pack(2, 1, 1, 0, action, b'', 0)
    size = ctypes.c_size_t(len(message) - 8)  # without the queue type
    return libc.msgsnd(queue, message, size, IPC_NOWAIT) == 0
  except (OSError, AttributeError):
    return False


def _send(action):
  """Start or stop mangoapp's log. Returns False when it cannot be reached."""
  if _send_to_queue(action):
    return True
  command = b':logging=1;' if action == START else b':logging=0;'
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
    self.path = None
    self._position = 0
    self._last_rows = 0.0
    self._restart = False
    self.without_hitch = None  # see _rate_without_hitch, for the last read

  @staticmethod
  def _rate_without_hitch(frametimes):
    """The rate of the other frames when one or two were stuck, else None."""
    limit = max(HITCH_MS, HITCH_RATIO * statistics.median(frametimes))
    normal = [frametime for frametime in frametimes if frametime <= limit]
    stuck = len(frametimes) - len(normal)
    return 1000 * len(normal) / sum(normal) if 0 < stuck <= HITCH_FRAMES else None

  def _logs(self):
    return [path for path in glob.glob(os.path.join(self.directory, 'mangoapp_*.csv'))
            if not path.endswith('_summary.csv')]

  def _is_log_name(self, path):
    return os.path.dirname(path) == self.directory and \
      re.fullmatch(r'mangoapp_[0-9_-]+\.csv', os.path.basename(path)) is not None

  def _is_active(self, path):
    try:
      return time.time() - os.lstat(path).st_mtime < ACTIVE_S
    except OSError:
      return False

  def start(self):
    self._before = set(self._logs())
    self._last_rows = time.monotonic()
    leftover = get_saved_settings().get(LOG_SETTING)
    if isinstance(leftover, str) and self._is_log_name(leftover):
      self._own.add(leftover)  # its late summary can be there without the log
    else:
      leftover = None
    foreign = [path for path in self._before - self._own if self._is_active(path)]
    if foreign:
      self._owned = False
      self._follow(foreign[0], at_end=True)
      return
    self._owned = True
    if leftover in self._before:
      self._rotate()
      self.clean_up()
      return
    self.path = None
    _send(START)

  def _rotate(self):
    """Stop the log. The next read starts a new one: file names have a
    resolution of one second, so doing both now would reopen the same file."""
    _send(STOP)
    if self.path:
      self._finished.add(self.path)
    self.path = None
    self._restart = True

  def stop(self):
    """Turn our log off. mangoapp writes a summary file a moment later, so call
    clean_up() again after CLEAN_UP_S."""
    if self._owned:
      self._find_log()
      _send(STOP)
      self.clean_up()
    self._owned = False
    self.path = None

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
    self.path = path
    try:
      self._position = os.lstat(path).st_size if at_end else 0
    except OSError:
      self._position = 0

  def _find_log(self):
    candidates = [path for path in self._logs() if path not in self._before | self._finished]
    if not candidates:
      return
    self._own.update(candidates)
    newest = max(candidates)  # the name holds the start time
    if newest != self.path:
      self._follow(newest)
      set_setting(LOG_SETTING, newest)
      self.clean_up(keep=newest)

  def read(self):
    """Average frame rate since the last call, or None without new frames."""
    if self._restart:
      self._restart = False
      _send(START)
    if self._owned:
      self._find_log()
    frametimes = self._read_frametimes() if self.path else []
    now = time.monotonic()
    self.without_hitch = None
    if frametimes:
      self.without_hitch = self._rate_without_hitch(frametimes)
      self._last_rows = now
      if self._owned and self._position > MAX_LOG_BYTES:
        self._rotate()
      return 1000 * len(frametimes) / sum(frametimes)
    if now - self._last_rows > RETRY_S:
      self._last_rows = now
      if self._owned:
        # Off first: mangoapp ignores a start while it logs, even when its file
        # is gone.
        self._rotate()
      else:
        self.start()
    return None

  def _read_new_bytes(self):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    descriptor = os.open(self.path, flags)
    try:
      if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        return b''
      return os.pread(descriptor, MAX_READ_BYTES, self._position)
    finally:
      os.close(descriptor)

  def _read_frametimes(self):
    try:
      data = self._read_new_bytes()
    except OSError:
      return []
    end = data.rfind(b'\n') + 1  # the last row may be half written
    if not end and len(data) == MAX_READ_BYTES:
      end = len(data)  # not a log: skip it
    self._position += end
    frametimes = []
    for row in data[:end].decode('utf-8', 'replace').splitlines():
      columns = row.split(',')
      try:
        float(columns[0])
        frametime = float(columns[1])
      except (IndexError, ValueError):
        continue  # headers
      if 0 < frametime < MAX_FRAMETIME_MS:
        frametimes.append(frametime)
    return frametimes
