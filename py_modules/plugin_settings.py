import os
import shutil
import decky_plugin
from settings import SettingsManager
from collections import deque 

settings_directory = os.environ["DECKY_PLUGIN_SETTINGS_DIR"]
settings_path = os.path.join(settings_directory, 'settings.json')
upstream_settings_path = os.path.join(os.path.dirname(settings_directory), 'SimpleDeckyTDP', 'settings.json')
# Written after the first import attempt so "Reset plugin settings" (which
# deletes settings.json) does not pull the upstream settings back in.
upstream_import_marker = os.path.join(settings_directory, '.upstream_settings_imported')

def import_upstream_settings():
  if os.path.exists(upstream_import_marker):
    return
  try:
    os.makedirs(settings_directory, exist_ok=True)
    if not os.path.exists(settings_path) and os.path.exists(upstream_settings_path):
      shutil.copy2(upstream_settings_path, settings_path)
      upstream_stat = os.stat(upstream_settings_path)
      os.chown(settings_path, upstream_stat.st_uid, upstream_stat.st_gid)
      decky_plugin.logger.info(f'{__name__} imported settings from {upstream_settings_path}')
    with open(upstream_import_marker, 'w') as marker:
      marker.write('1\n')
  except Exception as e:
    decky_plugin.logger.error(f'{__name__} import_upstream_settings {e}')

import_upstream_settings()
setting_file = SettingsManager(name="settings", settings_directory=settings_directory)
setting_file.read()

def deep_merge(origin, destination):
  for k, v in origin.items():
    if isinstance(v, dict):
      n = destination.setdefault(k, {})
      deep_merge(v, n)
    else:
      destination[k] = v

  return destination  

def get_saved_settings():
  setting_file.read()
  return setting_file.settings

def set_setting(name: str, value):
  return setting_file.setSetting(name, value)

def merge_tdp_profiles(tdp_profiles):
  settings = get_saved_settings()

  if not settings.get('tdpProfiles'):
    settings['tdpProfiles'] = {}
  profiles = settings['tdpProfiles']
  deep_merge(tdp_profiles, profiles)

  setting_file.settings['tdpProfiles'] = profiles
  setting_file.commit()

def get_tdp_profile(gameId):
  settings = get_saved_settings()

  if not settings.get('tdpProfiles'):
    settings['tdpProfiles'] = {}
  profiles = settings['tdpProfiles']
  return profiles.get(gameId, {})

def bootstrap_profile(game_id):
  settings = get_saved_settings()
  profiles = settings.get('tdpProfiles', {})
  
  default_profile = profiles.get('default')
  tdp_profile = profiles.get(game_id)

  if not tdp_profile and default_profile:
    merge_tdp_profiles({
      f"{game_id}": default_profile
    })

def per_game_profiles_enabled():
  settings = get_saved_settings()

  return settings.get("enableTdpProfiles", False)

def get_active_tdp_profile(gameId):
  settings = get_saved_settings()

  if settings.get("enableTdpProfiles", False):
    return get_tdp_profile(gameId)
  else:
    return get_tdp_profile('default')

def get_nested_setting(path):
  if not path:
    return None

  settings = get_saved_settings()
  pathValues = deque(path.split('.'))

  result = settings

  while len(pathValues) > 0 and result:
    result = result.get(pathValues.popleft())
  
  return result