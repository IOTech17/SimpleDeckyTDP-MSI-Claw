// Backend calls for the MSI Claw 8 EX AI+ panel (see py_modules/claw_features.py).
import { callable } from "@decky/api";

export type ClawConflict = { code: string; detail: string };

export type ClawRgbState = {
  enabled: boolean;
  effect: string;
  effects: string[];
  speed: number;
  speedMin: number;
  speedMax: number;
  brightness: number;
  maxBrightness: number;
  color: [number, number, number];
};

export type ClawState =
  | { supported: false }
  | {
      supported: true;
      burst: {
        supported: boolean;
        enabled: boolean;
        limit: number | null;
        range: [number, number] | null;
      };
      platformProfile: {
        available: boolean;
        choices: string[];
        current: string | null;
        saved: string | null;
      };
      fan: { modes: string[]; mode: string; rpm: (number | null)[] };
      rgb: ClawRgbState | null;
      conflicts: ClawConflict[];
    };

export const getClawState = callable<[], ClawState>("get_claw_state");

export const setClawBurst = callable<
  [enabled: boolean, limit: number | null, tdp: number | null],
  boolean
>("set_claw_burst");

export const setClawFanMode = callable<[mode: string], boolean>(
  "set_claw_fan_mode",
);

export const setClawPlatformProfile = callable<
  [profile: string | null],
  boolean
>("set_claw_platform_profile");

export const setClawRgb = callable<
  [state: Partial<ClawRgbState>],
  ClawRgbState | null
>("set_claw_rgb");

// Hue (0-359) <-> RGB at full saturation, scaled to the LED's max intensity.
export const hueToColor = (
  hue: number,
  max: number,
): [number, number, number] => {
  const h = (((hue % 360) + 360) % 360) / 60;
  const x = 1 - Math.abs((h % 2) - 1);
  const [r, g, b] =
    h < 1
      ? [1, x, 0]
      : h < 2
        ? [x, 1, 0]
        : h < 3
          ? [0, 1, x]
          : h < 4
            ? [0, x, 1]
            : h < 5
              ? [x, 0, 1]
              : [1, 0, x];
  return [Math.round(r * max), Math.round(g * max), Math.round(b * max)];
};

export const colorToHue = ([r, g, b]: [number, number, number]): number => {
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  if (max === min) return 0;
  const d = max - min;
  let h: number;
  if (max === r) h = ((g - b) / d) % 6;
  else if (max === g) h = (b - r) / d + 2;
  else h = (r - g) / d + 4;
  return Math.round((h * 60 + 360) % 360);
};
