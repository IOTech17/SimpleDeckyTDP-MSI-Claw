import os
import decky_plugin
import device_utils
from cpu_utils import INTEL_CPU_BOOST_PATH, get_online_cpus
from plugin_settings import get_saved_settings, set_setting

# "Smart" boost keeps boost on but caps each core class at a fraction of its
# own maximum frequency, so E-cores and LP E-cores cannot eat the iGPU's share
# of the package power budget while the P-cores stay fast.
#
# Fractions are ordered P-cores, E-cores, LP E-cores (base_frequency
# descending). They are relative so they follow the real hardware (SKU,
# firmware, future models) instead of hard-coded clocks. On the MSI Claw 8 EX
# AI+ (P 4.7 GHz, E 3.6 GHz, LP E 3.1 GHz) they give 3.4 / 2.5 / 1.8 GHz.
SMART_BOOST_FRACTIONS = [0.72, 0.70, 0.58]
CAP_STEP_KHZ = 100_000  # caps are rounded to 100 MHz

# Written to remove a cap. The kernel clamps it to the maximum that applies at
# any moment, so it stays correct when turbo is toggled later (writing the
# current cpuinfo_max_freq while turbo is off would pin the cores at base).
UNCAPPED_KHZ = 9999999

SMART_CAPS_APPLIED_SETTING = 'smartBoostCapsApplied'

def cpufreq_path(cpu_num, attribute):
  return f'/sys/devices/system/cpu/cpu{cpu_num}/cpufreq/{attribute}'

def read_base_frequency(cpu_num):
  with open(cpufreq_path(cpu_num, 'base_frequency'), 'r') as file:
    return int(file.read().strip())

def read_cpufreq_khz(cpu_num, attribute):
  with open(cpufreq_path(cpu_num, attribute), 'r') as file:
    return int(file.read().strip())

def get_cpu_classes():
  cpus_by_base_frequency = {}
  try:
    for cpu_num in get_online_cpus():
      cpus_by_base_frequency.setdefault(read_base_frequency(cpu_num), []).append(cpu_num)
  except Exception as e:
    decky_plugin.logger.error(f'{__name__} get_cpu_classes {e}')
    return []

  return [cpus_by_base_frequency[base] for base in sorted(cpus_by_base_frequency, reverse=True)]

def class_cap_khz(cpu_nums, fraction):
  """Cap for one core class: fraction of its max, rounded, within limits."""
  max_khz = max(read_cpufreq_khz(cpu, 'cpuinfo_max_freq') for cpu in cpu_nums)
  min_khz = max(read_cpufreq_khz(cpu, 'cpuinfo_min_freq') for cpu in cpu_nums)
  cap = int(round(max_khz * fraction / CAP_STEP_KHZ)) * CAP_STEP_KHZ
  return max(min_khz, min(max_khz, cap))

def get_smart_boost_caps():
  """Return [(cpu_nums, cap_khz), ...] for each core class, or [] on error."""
  try:
    return [(cpu_nums, class_cap_khz(cpu_nums, fraction))
            for cpu_nums, fraction in zip(get_cpu_classes(), SMART_BOOST_FRACTIONS)]
  except Exception as e:
    decky_plugin.logger.error(f'{__name__} get_smart_boost_caps {e}')
    return []

def supports_smart_boost():
  # Smart boost needs exactly three base-frequency classes (P, E and LP
  # E-cores), as on the Claw 8 EX AI+. Other CPUs keep the upstream toggle.
  return (
    device_utils.is_intel()
    and os.path.exists(INTEL_CPU_BOOST_PATH)
    and len(get_cpu_classes()) == len(SMART_BOOST_FRACTIONS)
  )

def write_max_freq(cpu_nums, khz):
  for cpu_num in cpu_nums:
    try:
      with open(cpufreq_path(cpu_num, 'scaling_max_freq'), 'w') as file:
        file.write(str(khz))
    except Exception as e:
      decky_plugin.logger.error(f'{__name__} write_max_freq cpu{cpu_num} {e}')

def smart_caps_applied():
  return bool(get_saved_settings().get(SMART_CAPS_APPLIED_SETTING, False))

def caps_currently_set(caps):
  """True if any core still runs at exactly our Smart cap (e.g. the flag was
  lost after a settings reset while the caps were active)."""
  try:
    return any(read_cpufreq_khz(cpu, 'scaling_max_freq') == cap
               for cpu_nums, cap in caps for cpu in cpu_nums)
  except Exception:
    return False

def set_smart_boost_caps(enabled):
  caps_applied = smart_caps_applied()
  caps = get_smart_boost_caps()

  if enabled:
    for cpu_nums, cap in caps:
      write_max_freq(cpu_nums, cap)
  elif caps_applied or caps_currently_set(caps):
    for cpu_nums, _ in caps:
      write_max_freq(cpu_nums, UNCAPPED_KHZ)

  if enabled != caps_applied:
    set_setting(SMART_CAPS_APPLIED_SETTING, enabled)
