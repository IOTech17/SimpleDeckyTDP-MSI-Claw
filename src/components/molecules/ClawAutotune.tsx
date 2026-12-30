// Autotune switch and what it is doing now (see py_modules/claw_autotune.py).
import { FC } from "react";
import {
  ClawAutotuneState,
  clawAutotuneMeasureAgain,
  setClawAutotune,
} from "../../backend/claw";
import {
  DeckyButton,
  DeckyField,
  DeckyRow,
  DeckyToggle,
} from "../atoms/DeckyFrontendLib";
import t from "../../i18n/i18n";

const PHASE_TEXT = {
  compare: ["CLAW_AUTOTUNE_COMPARE", "Comparing TDPs"],
  hold: ["CLAW_AUTOTUNE_HOLD", "Holding"],
} as const;

const statusText = ({ running, phase, fps }: ClawAutotuneState) => {
  if (!running || !phase) {
    return t("CLAW_AUTOTUNE_WAITING", "Starts with the next game.");
  }
  const [key, fallback] = PHASE_TEXT[phase];
  if (typeof fps !== "number") {
    return t("CLAW_AUTOTUNE_NO_FPS", "Waiting for the frame rate");
  }
  return `${t(key, fallback)}: ${fps} fps`;
};

const ClawAutotune: FC<{
  state: ClawAutotuneState;
  track: <T>(work: () => Promise<T>) => Promise<T>;
}> = ({ state, track }) => (
  <>
    <DeckyRow>
      <DeckyToggle
        label={t("CLAW_AUTOTUNE", "Autotune")}
        description={t(
          "CLAW_AUTOTUNE_DESC",
          "Finds the lowest TDP that keeps nearly the same frame rate in each game. The TDP slider is the maximum.",
        )}
        checked={state.enabled}
        onChange={(enabled: boolean) => track(() => setClawAutotune(enabled))}
      />
    </DeckyRow>
    {state.enabled && (
      <DeckyRow>
        <DeckyField
          label={state.running ? `${state.tdp} W / ${state.ceiling} W` : "-"}
          description={statusText(state)}
          bottomSeparator="none"
        />
      </DeckyRow>
    )}
    {state.enabled && state.phase === "hold" && (
      <DeckyRow>
        <DeckyButton
          layout="below"
          onClick={() => track(clawAutotuneMeasureAgain)}
        >
          {t("CLAW_AUTOTUNE_AGAIN", "Measure again")}
        </DeckyButton>
      </DeckyRow>
    )}
  </>
);

export default ClawAutotune;
