"""Wider VRR range for the Claw 8 EX AI+ screen: 30-120 Hz instead of 48-120 Hz.

The panel refreshes down to 30 Hz, but its EDID (the description it gives the
GPU driver) says 48, so games below 48 fps judder. This writes a corrected EDID
and points the kernel at it, the way Bazzite does for other handhelds:

  /etc/firmware/edid/<file>.bin       the corrected EDID
  rpm-ostree initramfs-etc --track    so it is there when the GPU driver starts
  rpm-ostree kargs                    firmware_class.path, drm.edid_firmware

It takes effect at the next restart, and so does removing it. The previous
entry in the boot menu always starts without it.

Safety: only the exact factory EDID known to work is changed (matched by
SHA-256), only its range bytes and checksums change, and an EDID override set
by anything else is left alone.

Adapted from ClawDeck (py_modules/clawdeck/edid.py at commit 07918cc), MIT
License, Copyright (c) 2026 IHulkSmashI and ClawDeck contributors. The EDID
catalog comes from Zendo-GIT's Intel VRR Range Fix (MIT). See
THIRD_PARTY_NOTICES.md.
"""
import glob
import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

try:
  from decky_plugin import logger
except ImportError:  # started on its own by remove_if_ours
  logger = logging.getLogger(__name__)

FIRMWARE_DIR = '/etc/firmware'
EDID_DIR = f'{FIRMWARE_DIR}/edid'
CONNECTOR = 'eDP-1'
EDID_GLOB = f'/sys/class/drm/card[0-9]*-{CONNECTOR}/edid'
CMDLINE_PATH = '/proc/cmdline'
FILE_PREFIX = 'sdtdp-claw-'
# Present when firmware_class.path was added by this module, not by the user.
PATH_MARKER = f'{FILE_PREFIX}added-firmware-path'

VRR_MIN = 30
VRR_MAX = 120

# Factory EDID of the Claw 8 AI+ / 8 EX AI+ panel (PN8007QB1-2, "CSW0801").
PANEL_ID = 'CSW0801'
PANEL_SHA256 = 'e49bc570225510b7c889ed292570f1345caa07f5840db57ea6998a403db5cef0'
PANEL_LENGTH = 256
# (min, max) byte pairs: base block range descriptor, DisplayID adaptive sync
RANGE_OFFSETS = [(95, 96), (142, 143)]
EDID_FILE = f'{FILE_PREFIX}{PANEL_ID.lower()}-{VRR_MIN}-{VRR_MAX}.bin'

BLOCK = 128
DISPLAYID_TAG = 0x70
# Rebuilding the initramfs takes a minute or more.
COMMAND_TIMEOUT_S = 900
# Uninstall: Decky also uninstalls a plugin to update it, so wait and see if it
# comes back. Then rpm-ostree may be busy with something else.
REMOVE_DELAY_S = 120
REMOVE_TRIES = 20
REMOVE_RETRY_S = 30

_lock = threading.Lock()
_job = {'busy': False, 'error': None}


# ---------------------------------------------------------------------------
# EDID bytes
# ---------------------------------------------------------------------------
def panel_id(edid):
  """Manufacturer id + product code, e.g. 'CSW0801'."""
  if len(edid) < 12:
    return ''
  packed = (edid[8] << 8) | edid[9]
  vendor = ''.join(chr(((packed >> shift) & 0x1F) + 64) for shift in (10, 5, 0))
  return f'{vendor}{edid[11]:02X}{edid[10]:02X}'


def vrr_range(edid):
  """(min, max) refresh rate from the range descriptor (tag 0xFD), or None."""
  for offset in (54, 72, 90, 108):
    descriptor = edid[offset:offset + 18]
    if len(descriptor) == 18 and descriptor[0] == 0 and descriptor[1] == 0 and descriptor[3] == 0xFD:
      return descriptor[5], descriptor[6]
  return None


def _displayid_section(edid, block_start):
  """(first, checksum) offsets of the DisplayID section in an extension."""
  first = block_start + 1
  checksum = first + 4 + edid[first + 1]
  return (first, checksum) if checksum < block_start + BLOCK - 1 else None


def checksums_ok(edid):
  if not edid or len(edid) % BLOCK:
    return False
  for start in range(0, len(edid), BLOCK):
    if sum(edid[start:start + BLOCK]) % 256:
      return False
    if start and edid[start] == DISPLAYID_TAG:
      section = _displayid_section(edid, start)
      if not section or sum(edid[section[0]:section[1] + 1]) % 256:
        return False
  return True


def _fix_checksums(edid):
  for start in range(0, len(edid), BLOCK):
    if start and edid[start] == DISPLAYID_TAG:
      # Linux drops a DisplayID section with a bad checksum, and with it the
      # 120 Hz mode.
      section = _displayid_section(edid, start)
      if section:
        edid[section[1]] = -sum(edid[section[0]:section[1]]) % 256
    edid[start + BLOCK - 1] = -sum(edid[start:start + BLOCK - 1]) % 256


def is_known_edid(edid):
  return len(edid) == PANEL_LENGTH and hashlib.sha256(edid).hexdigest() == PANEL_SHA256


def widen(edid):
  """The same EDID with a 30-120 Hz range. ValueError if it does not check out."""
  patched = bytearray(edid)
  for low, high in RANGE_OFFSETS:
    patched[low], patched[high] = VRR_MIN, VRR_MAX
  _fix_checksums(patched)
  result = bytes(patched)
  if vrr_range(result) != (VRR_MIN, VRR_MAX) or not checksums_ok(result):
    raise ValueError('the corrected EDID failed its own check')
  return result


# ---------------------------------------------------------------------------
# System state
# ---------------------------------------------------------------------------
def _read_bytes(path):
  try:
    with open(path, 'rb') as file:
      return file.read()
  except OSError:
    return b''


def _panel_edid():
  paths = sorted(glob.glob(EDID_GLOB))
  return _read_bytes(paths[0]) if paths else b''


def _clean_env():
  """Decky's bundled libraries break rpm-ostree if they leak into it."""
  drop = ('LD_LIBRARY_PATH', 'LD_PRELOAD', 'PYTHONPATH', 'PYTHONHOME')
  env = {key: value for key, value in os.environ.items() if key not in drop}
  env.setdefault('PATH', '/usr/bin:/usr/sbin:/bin:/sbin')
  return env


def _run(command):
  """(ok, output) of a system command."""
  try:
    result = subprocess.run(command, capture_output=True, text=True, timeout=COMMAND_TIMEOUT_S,
                            check=False, env=_clean_env())
  except (OSError, subprocess.SubprocessError) as e:
    return False, str(e)
  if result.returncode != 0:
    error = (result.stderr or result.stdout).strip()[-300:]
    logger.error(f'{__name__} {" ".join(command[:2])}: {error}')
    return False, error
  return True, result.stdout.strip()


def _has_rpm_ostree():
  return shutil.which('rpm-ostree') is not None


def _booted_args():
  return _read_bytes(CMDLINE_PATH).decode('utf-8', 'replace')


def _next_boot_args():
  """Kernel arguments of the next boot, or None if they cannot be read."""
  ok, output = _run(['rpm-ostree', 'kargs'])
  return output if ok and output else None


def _arg_values(cmdline, name):
  return re.findall(rf'(?:^|\s){re.escape(name)}=(\S+)', cmdline)


def _overrides(cmdline):
  """(ours, foreign) EDID overrides in a kernel command line."""
  values = _arg_values(cmdline, 'drm.edid_firmware')
  ours = [value for value in values if f'edid/{FILE_PREFIX}' in value]
  return ours, [value for value in values if value not in ours]


def _edid_path():
  return os.path.join(EDID_DIR, EDID_FILE)


def _marker_path():
  return os.path.join(EDID_DIR, PATH_MARKER)


def get_state():
  """State for the UI. Runs rpm-ostree, so call it off the event loop."""
  edid = _panel_edid()
  current = vrr_range(edid) if edid else None
  active = bool(_overrides(_booted_args())[0])
  state = {
    'supported': False,
    'reason': None,
    'range': list(current) if current else None,
    'active': active,
    'enabled': active,
    'busy': _job['busy'],
    'error': _job['error'],
  }
  if not _has_rpm_ostree():
    state['reason'] = 'no_rpm_ostree'
    return state
  if _job['busy']:
    # rpm-ostree is locked by our own change; report the rest without it.
    state['supported'] = True
    return state

  next_args = _next_boot_args()
  if next_args is None:
    state['reason'] = 'kargs_unreadable'
    return state
  ours, foreign = _overrides(next_args)
  state['enabled'] = bool(ours)
  if foreign and not ours:  # ours can always be turned off
    state['reason'] = 'other_override'
  elif not active and not ours and not is_known_edid(edid):
    state['reason'] = 'unknown_panel'
  else:
    state['supported'] = True
  return state


# ---------------------------------------------------------------------------
# Changes (slow: they rebuild the initramfs)
# ---------------------------------------------------------------------------
def _remove_file(path):
  try:
    os.remove(path)
  except FileNotFoundError:
    pass


def _enable():
  next_args = _next_boot_args()
  if next_args is None:
    return 'could not read the kernel arguments'
  ours, foreign = _overrides(next_args)
  if foreign:
    return f'another EDID override is set ({foreign[0]})'
  firmware_paths = _arg_values(next_args, 'firmware_class.path')
  if any(path != FIRMWARE_DIR for path in firmware_paths):
    return f'firmware_class.path is already set to {firmware_paths[0]}'
  if ours:
    return None

  path = _edid_path()
  edid = _panel_edid()
  if is_known_edid(edid):
    data = widen(edid)
  elif _overrides(_booted_args())[0] and vrr_range(edid) == (VRR_MIN, VRR_MAX) and checksums_ok(edid):
    data = edid  # turned off, then on again before restarting
  else:
    return 'this screen is not the one the fix was made for'

  os.makedirs(EDID_DIR, exist_ok=True)
  temporary = f'{path}.tmp'
  with open(temporary, 'wb') as file:
    file.write(data)
  os.replace(temporary, path)

  if not firmware_paths:
    with open(_marker_path(), 'wb'):
      pass
  ok, output = _run(['rpm-ostree', 'initramfs-etc', f'--track={path}'])
  if not ok:
    _remove_file(path)
    _remove_file(_marker_path())
    return f'initramfs: {output}'
  ok, output = _run(['rpm-ostree', 'kargs', f'--append-if-missing=firmware_class.path={FIRMWARE_DIR}',
                     f'--append-if-missing=drm.edid_firmware={CONNECTOR}:edid/{EDID_FILE}'])
  if not ok:
    if _run(['rpm-ostree', 'initramfs-etc', f'--untrack={path}'])[0]:
      _remove_file(path)
      _remove_file(_marker_path())
    return f'kernel arguments: {output}'
  return None


def _other_firmware_files():
  """Files in /etc/firmware that are not ours and still need the kernel to look there."""
  return [os.path.join(root, name) for root, _, names in os.walk(FIRMWARE_DIR) for name in names
          if not name.startswith(FILE_PREFIX)]


def _disable():
  next_args = _next_boot_args()
  if next_args is None:
    return 'could not read the kernel arguments'
  ours, foreign = _overrides(next_args)
  arguments = []
  kept = list(foreign)
  for value in ours:
    arguments.append(f'--delete-if-present=drm.edid_firmware={value}')
    others = [entry for entry in value.split(',') if f'edid/{FILE_PREFIX}' not in entry]
    if others:  # someone added another screen to our argument
      kept.append(','.join(others))
      arguments.append(f'--append-if-missing=drm.edid_firmware={kept[-1]}')
  if not kept and os.path.exists(_marker_path()) and FIRMWARE_DIR in _arg_values(next_args, 'firmware_class.path') \
      and not _other_firmware_files():
    arguments.append(f'--delete-if-present=firmware_class.path={FIRMWARE_DIR}')
  if arguments:
    ok, output = _run(['rpm-ostree', 'kargs', *arguments])
    if not ok:
      return f'kernel arguments: {output}'
  path = _edid_path()
  if os.path.exists(path):
    ok, output = _run(['rpm-ostree', 'initramfs-etc', f'--untrack={path}'])
    if not ok:
      return f'initramfs: {output}'  # keep the file: it is still tracked
    _remove_file(path)
  _remove_file(_marker_path())
  return None


def set_enabled(enabled):
  """Turn the wide range on or off for the next boot. Returns True on success."""
  if not _has_rpm_ostree() or not _lock.acquire(blocking=False):
    return False
  try:
    _job.update(busy=True, error=None)
    error = _enable() if enabled else _disable()
  except Exception as e:
    error = str(e)
  finally:
    _job['busy'] = False
    _lock.release()
  _job['error'] = error
  if error:
    logger.error(f'{__name__} set_enabled({enabled}): {error}')
  else:
    logger.info(f'{__name__} VRR {VRR_MIN}-{VRR_MAX} Hz {"on" if enabled else "off"} at the next restart')
  return error is None


def remove_if_ours():
  """Uninstall: leave no kernel arguments or files behind.

  Decky kills a plugin a few seconds after asking it to stop, and rpm-ostree
  needs minutes. So systemd runs a copy of this file, outside the plugin."""
  if not _has_rpm_ostree():
    return
  if not os.path.exists(_edid_path()) and not _overrides(_booted_args())[0]:
    return
  plugin = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
  directory = tempfile.mkdtemp(prefix='sdtdp-claw-vrr-', dir='/run')  # root only
  script = os.path.join(directory, 'remove_vrr.py')
  shutil.copyfile(os.path.abspath(__file__), script)
  ok, output = _run(['systemd-run', '--no-block', '--collect', '/usr/bin/python3', '-I', '-B', script, plugin])
  if not ok:
    logger.error(f'{__name__} could not start the removal: {output}')
    shutil.rmtree(directory, ignore_errors=True)


def _remove_from_copy(plugin):
  logging.basicConfig(level=logging.INFO)
  time.sleep(REMOVE_DELAY_S)
  for _ in range(REMOVE_TRIES):
    if os.path.exists(plugin):
      logger.info('the plugin is installed again, nothing removed')
      break
    if set_enabled(False):
      break
    time.sleep(REMOVE_RETRY_S)
  shutil.rmtree(os.path.dirname(os.path.abspath(__file__)), ignore_errors=True)


if __name__ == '__main__' and os.path.basename(sys.argv[0]) == 'remove_vrr.py':
  _remove_from_copy(sys.argv[1])
