#!/usr/bin/env bash
# Read-only diagnostics for SimpleDeckyTDP-MSI-Claw bug reports.
#
#   bash scripts/claw-diagnose.sh > claw-diagnose.txt
#   curl -fsSL https://raw.githubusercontent.com/IOTech17/SimpleDeckyTDP-MSI-Claw/main/scripts/claw-diagnose.sh | bash > claw-diagnose.txt
#
# Changes nothing and needs no root. It does not print serial numbers, MAC or
# IP addresses. Review the output before attaching it to an issue.
set -u

PLUGIN="SimpleDeckyTDP-MSI-Claw"

section() { printf '\n== %s\n' "$1"; }
show() { [ -r "$1" ] && printf '%s=%s\n' "${2:-$1}" "$(tr -d '\0' < "$1" 2>/dev/null | head -c 300)"; }

section "System"
grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release 2>/dev/null
echo "kernel=$(uname -r)"
for f in sys_vendor product_name product_family board_name bios_version; do
  show "/sys/class/dmi/id/$f" "$f"
done

section "CPU"
grep -m1 'model name' /proc/cpuinfo
echo "cpus=$(nproc)"
show /sys/devices/system/cpu/cpu0/cpufreq/scaling_driver scaling_driver
show /sys/devices/system/cpu/intel_pstate/status intel_pstate
show /sys/devices/system/cpu/intel_pstate/no_turbo no_turbo
show /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor governor
show /sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference epp
echo "cpu base/max/scaling_max kHz:"
for c in /sys/devices/system/cpu/cpu[0-9]*/cpufreq; do
  n=${c%/cpufreq}; n=${n##*cpu}
  printf '  cpu%s %s %s %s\n' "$n" "$(cat "$c/base_frequency" 2>/dev/null)" \
    "$(cat "$c/cpuinfo_max_freq" 2>/dev/null)" "$(cat "$c/scaling_max_freq" 2>/dev/null)"
done

section "RAPL power limits"
for d in /sys/class/powercap/intel-rapl-mmio:0 /sys/class/powercap/intel-rapl:0; do
  [ -e "$d" ] || { echo "$d missing"; continue; }
  echo "$d enabled=$(cat "$d/enabled" 2>/dev/null)"
  for i in 0 1 2; do
    [ -e "$d/constraint_${i}_name" ] || continue
    printf '  %s limit=%s max=%s window=%s\n' "$(cat "$d/constraint_${i}_name")" \
      "$(cat "$d/constraint_${i}_power_limit_uw" 2>/dev/null)" \
      "$(cat "$d/constraint_${i}_max_power_uw" 2>/dev/null)" \
      "$(cat "$d/constraint_${i}_time_window_us" 2>/dev/null)"
  done
done

section "MSI firmware attributes"
for a in /sys/class/firmware-attributes/*/attributes/*/; do
  [ -d "$a" ] || continue
  printf '%s:' "$a"
  for f in current_value default_value min_value max_value; do printf ' %s=%s' "$f" "$(cat "$a/$f" 2>/dev/null)"; done
  echo
done
show /sys/firmware/acpi/platform_profile platform_profile
show /sys/firmware/acpi/platform_profile_choices platform_profile_choices
for p in /sys/class/platform-profile/*/; do
  [ -d "$p" ] || continue
  echo "$(cat "$p/name" 2>/dev/null): $(cat "$p/profile" 2>/dev/null) [$(cat "$p/choices" 2>/dev/null)]"
done

section "Fans (hwmon)"
for h in /sys/class/hwmon/hwmon*; do
  name=$(cat "$h/name" 2>/dev/null)
  compgen -G "$h/fan[0-9]*" >/dev/null || compgen -G "$h/pwm[0-9]*" >/dev/null || continue
  echo "$name:"
  for f in "$h"/fan*_input "$h"/pwm*_enable "$h"/pwm*_auto_point*; do
    [ -r "$f" ] && printf '  %s=%s\n' "$(basename "$f")" "$(cat "$f" 2>/dev/null)"
  done
done

section "LEDs"
for l in /sys/class/leds/*rgb*; do
  [ -d "$l" ] || continue
  echo "$(basename "$l"):"
  for f in enabled effect effect_index speed speed_range brightness max_brightness multi_index multi_intensity; do
    show "$l/$f" "  $f"
  done
done

section "Battery"
for p in /sys/class/power_supply/*; do
  [ "$(cat "$p/type" 2>/dev/null)" = Battery ] || continue
  echo "$(basename "$p"):"
  for f in status capacity charge_control_end_threshold charge_control_start_threshold cycle_count scope; do
    show "$p/$f" "  $f"
  done
done

section "Services that may also control power"
# hhd runs as a per-user instance (hhd@<user>) on Bazzite, so match by pattern.
systemctl list-units --type=service --state=active --no-legend --plain \
  'plugin_loader*' 'powerstation*' 'inputplumber*' 'hhd*' 'thermald*' 'tuned*' 'power-profiles-daemon*' 2>/dev/null \
  | awk '{print $1 ": active"}'
command -v busctl >/dev/null && busctl --system get-property org.shadowblip.PowerStation \
  /org/shadowblip/Performance/GPU/card0 org.shadowblip.GPU.Card.TDP TDP 2>/dev/null | sed 's/^/powerstation TDP: /'

section "Decky plugins"
for d in "$HOME"/homebrew/plugins/*/; do
  [ -f "$d/package.json" ] || continue
  printf '%s %s\n' "$(basename "$d")" "$(grep -m1 '"version"' "$d/package.json" | tr -d ' ,"' | sed 's/version://')"
done

section "Plugin log (last 40 lines)"
log=$(ls -t "$HOME/homebrew/logs/$PLUGIN"/*.log 2>/dev/null | head -n1)
if [ -n "$log" ]; then tail -n 40 "$log"; else echo "no log found"; fi
