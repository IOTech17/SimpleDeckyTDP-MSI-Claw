// Autotune switch and what it is doing now (see py_modules/claw_autotune.py).
import { FC, useEffect, useMemo, useRef, useState } from "react";
import { debounce } from "lodash";
import {
  ClawAutotuneState,
  clawAutotuneMeasureAgain,
  setClawAutotune,
  setClawAutotuneTarget,
} from "../../backend/claw";
import {
  DeckyButton,
  DeckyField,
  DeckyRow,
  DeckySlider,
  DeckyToggle,
} from "../atoms/DeckyFrontendLib";
import t from "../../i18n/i18n";

const DEFAULT_TARGET_FPS = 60;
const TARGET_STEP_FPS = 5;
const TARGET_DEBOUNCE_MS = 500;

const PHASE_TEXT = {
  compare: ["CLAW_AUTOTUNE_COMPARE", "Comparing TDPs"],
  hold: ["CLAW_AUTOTUNE_HOLD", "Holding"],
  target: ["CLAW_AUTOTUNE_FOLLOW", "Following the target"],
} as const;

const statusText = ({
  running,
  phase,
  fps,
  target,
  tdp,
  ceiling,
}: ClawAutotuneState) => {
  if (!running || !phase) {
    return t("CLAW_AUTOTUNE_WAITING", "Starts with the next game.");
  }
  const [key, fallback] = PHASE_TEXT[phase];
  if (typeof fps !== "number") {
    return t("CLAW_AUTOTUNE_NO_FPS", "Waiting for the frame rate");
  }
  if (phase === "target" && target) {
    // The same tolerance as TARGET_LOW in claw_autotune.py.
    const text =
      tdp === ceiling && fps < 0.97 * target
        ? t("CLAW_AUTOTUNE_SHORT", "Not reached at the maximum TDP")
        : t(key, fallback);
    return `${text}: ${fps} / ${target} fps`;
  }
  return `${t(key, fallback)}: ${fps} fps`;
};

type Track = <T>(work: () => Promise<T>) => Promise<T>;

// Saved for the running game, so it is shown only while one runs.
const TargetFps: FC<{ state: ClawAutotuneState; track: Track }> = ({
  state,
  track,
}) => {
  const [target, setTarget] = useState(state.target);
  const queued = useRef(false);
  const send = useMemo(
    () =>
      debounce((gameId: string, fps: number | null) => {
        queued.current = false;
        track(() => setClawAutotuneTarget(gameId, fps));
      }, TARGET_DEBOUNCE_MS),
    [track],
  );
  useEffect(() => () => void send.flush(), [send]);
  useEffect(() => {
    if (!queued.current) setTarget(state.target);
  }, [state]);

  const update = (fps: number | null) => {
    setTarget(fps);
    queued.current = true;
    send(state.gameId, fps);
  };

  return (
    <>
      <DeckyRow>
        <DeckyToggle
          label={t("CLAW_AUTOTUNE_TARGET", "Target frame rate")}
          description={t(
            "CLAW_AUTOTUNE_TARGET_DESC",
            "Raises and lowers the TDP to stay at this frame rate in this game. Generated frames count.",
          )}
          checked={target !== null}
          onChange={(on: boolean) => update(on ? DEFAULT_TARGET_FPS : null)}
        />
      </DeckyRow>
      {target !== null && (
        <DeckyRow>
          <DeckySlider
            label={t("CLAW_AUTOTUNE_TARGET_FPS", "Target (fps)")}
            value={target}
            min={state.targetRange[0]}
            max={state.targetRange[1]}
            step={TARGET_STEP_FPS}
            showValue
            onChange={update}
          />
        </DeckyRow>
      )}
    </>
  );
};

const ClawAutotune: FC<{
  state: ClawAutotuneState;
  track: Track;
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
    {state.enabled && state.running && (
      <TargetFps key={state.gameId} state={state} track={track} />
    )}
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
