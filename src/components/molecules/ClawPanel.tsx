// "MSI Claw" panel: burst limit, performance mode, fans, joystick lighting and
// warnings about other tools fighting the plugin. Self-contained (local state,
// direct backend calls) so upstream merges never touch it.
import { FC, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSelector } from "react-redux";
import { debounce } from "lodash";
import {
  ClawAutotuneState,
  ClawRgbState,
  ClawState,
  colorToHue,
  getClawState,
  hueToColor,
  setClawBurst,
  setClawFanMode,
  setClawGpuEfficiency,
  setClawPlatformProfile,
  setClawRgb,
} from "../../backend/claw";
import { getCurrentTdpInfoSelector } from "../../redux-modules/settingsSlice";
import {
  DeckyField,
  DeckyRow,
  DeckySection,
  DeckySlider,
  DeckyToggle,
  NotchLabel,
} from "../atoms/DeckyFrontendLib";
import ErrorBoundary from "../ErrorBoundary";
import ClawAutotune from "./ClawAutotune";
import ClawVrr from "./ClawVrr";
import t from "../../i18n/i18n";

const REFRESH_MS = 5000;
// Lighting changes are written to the controller's flash: wait until the
// user stops moving a slider before sending them.
const RGB_DEBOUNCE_MS = 800;
const BURST_DEBOUNCE_MS = 500;
const COLOR_EFFECTS = ["monocolor", "breathe"];
const FIRMWARE_PROFILE = "firmware";
// MSI's firmware default burst limit; used when the slider is first shown.
const DEFAULT_BURST_W = 37;

const label = (key: string, fallback: string) => t(key, fallback);

const notches = (labels: string[]): NotchLabel[] =>
  labels.map((text, index) => ({
    notchIndex: index,
    label: text,
    value: index,
  }));

const CONFLICT_TEXT: Record<string, [string, string]> = {
  upstream_plugin: [
    "CLAW_CONFLICT_UPSTREAM",
    "SimpleDeckyTDP is also installed. Uninstall it: both plugins set TDP.",
  ],
  hhd: [
    "CLAW_CONFLICT_HHD",
    "Handheld Daemon is running. Turn off its TDP and fan controls.",
  ],
  tdp_overridden: [
    "CLAW_CONFLICT_TDP",
    "Another tool changed the TDP. Turn off Steam's TDP limit (Quick Access > Performance).",
  ],
  fan_overridden: [
    "CLAW_CONFLICT_FAN",
    "The fans were switched back to firmware control by another tool.",
  ],
  profile_overridden: [
    "CLAW_CONFLICT_PROFILE",
    "Another tool changed the performance mode.",
  ],
};

const profileLabel = (profile: string) =>
  ({
    [FIRMWARE_PROFILE]: label("CLAW_PROFILE_FIRMWARE", "Firmware"),
    "low-power": label("CLAW_PROFILE_LOW_POWER", "Eco"),
    balanced: label("CLAW_PROFILE_BALANCED", "Balanced"),
    "balanced-performance": label("CLAW_PROFILE_BALANCED_PERF", "Comfort"),
    performance: label("CLAW_PROFILE_PERFORMANCE", "Sport"),
  })[profile] || profile;

const fanLabel = (mode: string) =>
  ({
    auto: label("CLAW_FAN_AUTO", "Auto"),
    quiet: label("CLAW_FAN_QUIET", "Quiet"),
    performance: label("CLAW_FAN_PERFORMANCE", "Cool"),
  })[mode] || mode;

const ClawPanel: FC<{
  onAutotune: (autotune: ClawAutotuneState | null) => void;
}> = ({ onAutotune }) => {
  const [state, setState] = useState<ClawState | null>(null);
  const [rgb, setRgb] = useState<ClawRgbState | null>(null);
  const [burstLimit, setBurstLimit] = useState<number | null>(null);
  const pendingWrites = useRef(0);
  const { tdp } = useSelector(getCurrentTdpInfoSelector);
  const tdpRef = useRef(tdp);
  tdpRef.current = tdp;

  const refresh = useCallback(async () => {
    if (pendingWrites.current > 0) return; // don't overwrite edits in flight
    try {
      const next = await getClawState();
      setState(next);
      onAutotune(
        next.supported && next.autotune.available ? next.autotune : null,
      );
      if (next.supported) {
        setRgb(next.rgb);
        setBurstLimit(next.burst.limit);
      }
    } catch {
      setState({ supported: false });
      onAutotune(null);
    }
  }, [onAutotune]);

  useEffect(() => {
    refresh();
    const id = window.setInterval(refresh, REFRESH_MS);
    return () => window.clearInterval(id);
  }, [refresh]);

  const track = useCallback(
    async <T,>(work: () => Promise<T>) => {
      pendingWrites.current += 1;
      try {
        return await work();
      } finally {
        pendingWrites.current -= 1;
        refresh();
      }
    },
    [refresh],
  );

  // Lighting edits accumulate here and are sent as one debounced write. A
  // queued edit counts as pending so a refresh cannot undo it on screen.
  const rgbPatch = useRef<Partial<ClawRgbState>>({});
  const burstQueued = useRef(false);

  const sendRgb = useMemo(
    () =>
      debounce(() => {
        const patch = rgbPatch.current;
        rgbPatch.current = {};
        pendingWrites.current -= 1;
        track(() => setClawRgb(patch));
      }, RGB_DEBOUNCE_MS),
    [track],
  );
  const sendBurst = useMemo(
    () =>
      debounce((limit: number) => {
        burstQueued.current = false;
        pendingWrites.current -= 1;
        track(() => setClawBurst(true, limit, tdpRef.current ?? null));
      }, BURST_DEBOUNCE_MS),
    [track],
  );
  useEffect(
    () => () => {
      // Send queued edits when the panel closes so no change is lost.
      sendRgb.flush();
      sendBurst.flush();
    },
    [sendRgb, sendBurst],
  );

  const updateRgb = (patch: Partial<ClawRgbState>) => {
    if (!rgb) return;
    setRgb({ ...rgb, ...patch });
    if (Object.keys(rgbPatch.current).length === 0) pendingWrites.current += 1;
    rgbPatch.current = { ...rgbPatch.current, ...patch };
    sendRgb();
  };

  const updateBurst = (limit: number) => {
    setBurstLimit(limit);
    if (!burstQueued.current) {
      burstQueued.current = true;
      pendingWrites.current += 1;
    }
    sendBurst(limit);
  };

  if (!state || !state.supported) {
    return null;
  }

  const { burst, platformProfile, fan, conflicts, autotune, gpuEfficiency } =
    state;
  const profiles = [FIRMWARE_PROFILE, ...platformProfile.choices];
  const profileIndex = Math.max(
    0,
    profiles.indexOf(platformProfile.saved ?? FIRMWARE_PROFILE),
  );
  const rpm = fan.rpm.filter((value) => typeof value === "number");

  return (
    <DeckySection title={label("CLAW_TITLE", "MSI Claw")}>
      <ErrorBoundary title="MSI Claw">
        {conflicts.map(({ code, detail }) => {
          const [key, fallback] = CONFLICT_TEXT[code] || ["", detail];
          return (
            <DeckyRow key={code}>
              <DeckyField
                label={`⚠ ${label("CLAW_CONFLICT_TITLE", "Conflict")}`}
                description={`${key ? label(key, fallback) : fallback} (${detail})`}
                bottomSeparator="none"
              />
            </DeckyRow>
          );
        })}

        {autotune.available && <ClawAutotune state={autotune} track={track} />}

        {burst.supported && burst.range && (
          <>
            <DeckyRow>
              <DeckyToggle
                label={label("CLAW_BURST_ENABLE", "Custom burst limit (PL2)")}
                description={label(
                  "CLAW_BURST_DESC",
                  "Off: bursts are limited to the TDP. On: short bursts may reach the limit below.",
                )}
                checked={burst.enabled}
                onChange={(enabled: boolean) => {
                  if (burstQueued.current) {
                    // Drop a queued slider write so it cannot re-enable burst.
                    sendBurst.cancel();
                    burstQueued.current = false;
                    pendingWrites.current -= 1;
                  }
                  const [low, high] = burst.range!;
                  const limit =
                    burstLimit ??
                    Math.min(high, Math.max(low, DEFAULT_BURST_W));
                  track(() =>
                    setClawBurst(
                      enabled,
                      enabled ? limit : null,
                      tdpRef.current ?? null,
                    ),
                  );
                }}
              />
            </DeckyRow>
            {burst.enabled && (
              <DeckyRow>
                <DeckySlider
                  label={label("CLAW_BURST_LIMIT", "Burst limit")}
                  description={
                    typeof tdp === "number" &&
                    (burstLimit ?? DEFAULT_BURST_W) <= tdp
                      ? label(
                          "CLAW_BURST_BELOW_TDP",
                          "At or below the TDP: bursts use the TDP.",
                        )
                      : undefined
                  }
                  value={burstLimit ?? DEFAULT_BURST_W}
                  min={burst.range[0]}
                  max={burst.range[1]}
                  step={1}
                  showValue
                  valueSuffix=" W"
                  onChange={updateBurst}
                />
              </DeckyRow>
            )}
          </>
        )}

        {platformProfile.available && platformProfile.choices.length > 0 && (
          <DeckyRow>
            <DeckySlider
              label={label("CLAW_PROFILE", "Performance mode")}
              description={label(
                "CLAW_PROFILE_DESC",
                "MSI firmware mode. Firmware: leave it unchanged.",
              )}
              value={profileIndex}
              min={0}
              max={profiles.length - 1}
              step={1}
              notchCount={profiles.length}
              notchLabels={notches(profiles.map(profileLabel))}
              notchTicksVisible
              onChange={(index: number) => {
                const profile = profiles[index];
                track(() =>
                  setClawPlatformProfile(
                    profile === FIRMWARE_PROFILE ? null : profile,
                  ),
                );
              }}
            />
          </DeckyRow>
        )}

        {fan.modes.length > 1 && (
          <DeckyRow>
            <DeckySlider
              label={label("CLAW_FAN", "Fans")}
              description={
                rpm.length > 0 ? `${rpm.join(" / ")} RPM` : undefined
              }
              value={Math.max(0, fan.modes.indexOf(fan.mode))}
              min={0}
              max={fan.modes.length - 1}
              step={1}
              notchCount={fan.modes.length}
              notchLabels={notches(fan.modes.map(fanLabel))}
              notchTicksVisible
              onChange={(index: number) =>
                track(() => setClawFanMode(fan.modes[index]))
              }
            />
          </DeckyRow>
        )}

        {gpuEfficiency.supported && (
          <DeckyRow>
            <DeckyToggle
              label={label("CLAW_GPU_EFFICIENCY", "GPU efficiency mode")}
              description={label(
                "CLAW_GPU_EFFICIENCY_DESC",
                "The GPU prefers its most efficient clock. No saving was measured in the one game tested; may stutter at scene changes.",
              )}
              checked={gpuEfficiency.enabled}
              onChange={(enabled: boolean) =>
                track(() => setClawGpuEfficiency(enabled))
              }
            />
          </DeckyRow>
        )}

        <ClawVrr />

        {rgb && (
          <>
            <DeckyRow>
              <DeckyToggle
                label={label("CLAW_RGB_ENABLE", "Joystick lighting")}
                checked={rgb.enabled}
                onChange={(enabled: boolean) => updateRgb({ enabled })}
              />
            </DeckyRow>
            {rgb.enabled && (
              <>
                {rgb.effects.length > 1 && (
                  <DeckyRow>
                    <DeckySlider
                      label={label("CLAW_RGB_EFFECT", "Effect")}
                      value={Math.max(0, rgb.effects.indexOf(rgb.effect))}
                      min={0}
                      max={rgb.effects.length - 1}
                      step={1}
                      notchCount={rgb.effects.length}
                      notchLabels={notches(rgb.effects)}
                      notchTicksVisible
                      onChange={(index: number) =>
                        updateRgb({ effect: rgb.effects[index] })
                      }
                    />
                  </DeckyRow>
                )}
                {COLOR_EFFECTS.includes(rgb.effect) && (
                  <DeckyRow>
                    <DeckySlider
                      label={label("CLAW_RGB_COLOR", "Color (hue)")}
                      value={colorToHue(rgb.color)}
                      min={0}
                      max={359}
                      step={5}
                      showValue
                      valueSuffix="°"
                      onChange={(hue: number) =>
                        updateRgb({ color: hueToColor(hue, rgb.maxBrightness) })
                      }
                    />
                  </DeckyRow>
                )}
                {rgb.effect !== "monocolor" && (
                  <DeckyRow>
                    <DeckySlider
                      label={label("CLAW_RGB_SPEED", "Speed")}
                      value={rgb.speed}
                      min={rgb.speedMin}
                      max={rgb.speedMax}
                      step={1}
                      showValue
                      onChange={(speed: number) => updateRgb({ speed })}
                    />
                  </DeckyRow>
                )}
                <DeckyRow>
                  <DeckySlider
                    label={label("CLAW_RGB_BRIGHTNESS", "Brightness")}
                    value={rgb.brightness}
                    min={0}
                    max={rgb.maxBrightness}
                    step={5}
                    showValue
                    onChange={(brightness: number) => updateRgb({ brightness })}
                  />
                </DeckyRow>
              </>
            )}
          </>
        )}
      </ErrorBoundary>
    </DeckySection>
  );
};

export default ClawPanel;
