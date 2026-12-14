"""Minimal stand-ins for the Decky runtime so py_modules can be imported in CI."""
import json
import logging
import os
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS_DIR = tempfile.mkdtemp(prefix='sdtdp-test-settings-')


class SettingsManager:
  def __init__(self, name, settings_directory):
    self.path = os.path.join(settings_directory, f'{name}.json')
    self.settings = {}

  def read(self):
    if os.path.exists(self.path):
      with open(self.path) as file:
        self.settings = json.load(file)

  def setSetting(self, name, value):
    self.settings[name] = value
    self.commit()

  def commit(self):
    with open(self.path, 'w') as file:
      json.dump(self.settings, file)


def install():
  if 'decky_plugin' in sys.modules:
    return
  os.environ.setdefault('DECKY_PLUGIN_SETTINGS_DIR', SETTINGS_DIR)

  decky = types.ModuleType('decky_plugin')
  decky.logger = logging.getLogger('decky-test')
  decky.DECKY_PLUGIN_DIR = os.path.join(SETTINGS_DIR, 'plugin')
  decky.DECKY_USER_HOME = SETTINGS_DIR
  decky.DECKY_PLUGIN_VERSION = 'test'
  sys.modules['decky_plugin'] = decky

  settings = types.ModuleType('settings')
  settings.SettingsManager = SettingsManager
  sys.modules['settings'] = settings

  sys.path.insert(0, os.path.join(ROOT, 'py_modules'))


def write(path, value):
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, 'w') as file:
    file.write(str(value))


def read(path):
  with open(path) as file:
    return file.read().strip()
