// VRR 30-120 Hz switch (see py_modules/claw_vrr.py). Loaded on its own, not
// with the 5 s panel refresh: the backend has to ask rpm-ostree.
import { useCallback, useEffect, useState } from "react";
import {
  ClawVrrState,
  getClawVrrState,
  setClawVrr,
} from "../../backend/claw";
import { DeckyRow, DeckyToggle } from "../atoms/DeckyFrontendLib";
import t from "../../i18n/i18n";

const BUSY_REFRESH_MS = 5000;

const description = ({ range, active, enabled, busy, error }: ClawVrrState) => {
  const lines = [
    t(
      "CLAW_VRR_DESC",
      "Smoother below 48 fps. Changes a system setting and needs a restart. Turn it off if the screen flickers.",
    ),
  ];
  if (range) lines.push(`${range[0]}-${range[1]} Hz.`);
  if (busy) {
    lines.push(t("CLAW_VRR_BUSY", "Working. This can take a few minutes."));
  } else if (error) {
    lines.push(`${t("CLAW_VRR_FAILED", "Failed")}: ${error}`);
  } else if (active !== enabled) {
    lines.push(t("CLAW_VRR_RESTART", "Restart the Claw to apply this."));
  }
  return lines.join(" ");
};

const ClawVrr = () => {
  const [state, setState] = useState<ClawVrrState | null>(null);

  const refresh = useCallback(async () => {
    try {
      setState(await getClawVrrState());
    } catch {
      setState(null);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const busy = !!state?.busy;
  useEffect(() => {
    if (!busy) return undefined;
    const id = window.setInterval(refresh, BUSY_REFRESH_MS);
    return () => window.clearInterval(id);
  }, [busy, refresh]);

  if (!state?.supported) return null;

  return (
    <DeckyRow>
      <DeckyToggle
        label={t("CLAW_VRR", "VRR from 30 Hz (experimental)")}
        description={description(state)}
        checked={state.enabled}
        disabled={busy}
        onChange={async (enabled: boolean) => {
          setState({ ...state, enabled, busy: true, error: null });
          try {
            await setClawVrr(enabled);
          } finally {
            refresh();
          }
        }}
      />
    </DeckyRow>
  );
};

export default ClawVrr;
