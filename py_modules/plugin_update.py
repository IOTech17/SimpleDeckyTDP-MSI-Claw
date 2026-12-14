import os
import stat
import decky_plugin
import subprocess
import urllib.request
import json
import ssl
import shutil
import tempfile
import zipfile
from plugin_settings import settings_path

# Set these two to the GitHub account/repository that hosts this fork before
# publishing a release. The bulk rename that produced this fork turned the
# original URL into a repository that does not exist, so the OTA updater would
# 404 until these are filled in. Keeping them as constants means there is only
# one place to change.
GITHUB_OWNER = "IOTech17"
GITHUB_REPO = "SimpleDeckyTDP-MSI-Claw"

API_URL = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"

RELEASE_ASSET_NAME = "simpledeckytdp-msi-claw.zip"

def restart_decky_loader():
  env = os.environ.copy()
  env["LD_LIBRARY_PATH"] = ""
  cmd = f'echo "sudo systemctl restart plugin_loader.service" | sh'

  return subprocess.run(cmd, shell=True, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)

def recursive_chmod(path, perms):
  for dirpath, dirnames, filenames in os.walk(path):
    current_perms = os.stat(dirpath).st_mode
    os.chmod(dirpath, current_perms | perms)
    for filename in filenames:
      os.chmod(os.path.join(dirpath, filename), current_perms | perms)

# Decky's bundled Python may not find the system CA store on its own, so look
# for the distro bundle explicitly (Fedora/Bazzite, then Arch/SteamOS/Debian).
CA_BUNDLE_CANDIDATES = [
  '/etc/pki/tls/certs/ca-bundle.crt',
  '/etc/ssl/certs/ca-certificates.crt',
  '/etc/ssl/cert.pem',
]

def ssl_context():
  for cafile in CA_BUNDLE_CANDIDATES:
    if os.path.exists(cafile):
      return ssl.create_default_context(cafile=cafile)
  return ssl.create_default_context()

def download_latest_build():
  gcontext = ssl_context()

  response = urllib.request.urlopen(API_URL, context=gcontext)
  json_data = json.load(response)

  download_url = next(
    (asset.get("browser_download_url")
     for asset in json_data.get("assets", [])
     if asset.get("name") == RELEASE_ASSET_NAME),
    None
  )
  if not download_url:
    raise RuntimeError(f'release has no {RELEASE_ASSET_NAME} asset')

  file_path = os.path.join(tempfile.mkdtemp(prefix='sdtdp-ota-'), RELEASE_ASSET_NAME)

  with urllib.request.urlopen(download_url, context=gcontext) as response, open(file_path, 'wb') as output_file:
    output_file.write(response.read())

  return file_path

def ota_update():
  downloaded_filepath = download_latest_build()
  download_dir = os.path.dirname(downloaded_filepath)
  plugin_dir = decky_plugin.DECKY_PLUGIN_DIR
  plugin_name = os.path.basename(plugin_dir)

  try:
    # Unpack and validate before touching the installed plugin, so a bad or
    # truncated download never leaves the plugin uninstalled.
    extract_dir = os.path.join(download_dir, 'extract')
    with zipfile.ZipFile(downloaded_filepath) as archive:
      archive.extractall(extract_dir)
    new_plugin_dir = os.path.join(extract_dir, plugin_name)
    if not os.path.isfile(os.path.join(new_plugin_dir, 'dist', 'index.js')):
      raise RuntimeError(f'archive does not contain {plugin_name}/dist/index.js')

    try:
      recursive_chmod(plugin_dir, stat.S_IWUSR)
      shutil.rmtree(plugin_dir)
    except Exception as e:
      decky_plugin.logger.error(f'ota error during removal of old plugin {e}')

    shutil.copytree(new_plugin_dir, plugin_dir)
  finally:
    shutil.rmtree(download_dir, ignore_errors=True)

  return restart_decky_loader()

def get_latest_version():
  gcontext = ssl_context()

  response = urllib.request.urlopen(API_URL, context=gcontext)
  json_data = json.load(response)

  tag = json_data.get("tag_name")
  # if tag is a v* tag, remove the v
  if tag.startswith("v"):
      tag = tag[1:]
  return tag

def reset_settings():
  try:
    settings_file = settings_path
    os.remove(settings_file)

    decky_plugin.logger.info(f'removed settings file at {settings_file}')

    restart_decky_loader()

    return result
  except Exception as e:
    decky_plugin.logger.error(f'error during plugin settings reset {e}')
