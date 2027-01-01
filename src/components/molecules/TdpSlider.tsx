import { useTdpRange } from "../../hooks/useTdpRange";
import { useSetTdp } from "../../hooks/useTdpProfiles";
import { useSelector } from "react-redux";
import { getCurrentTdpInfoSelector } from "../../redux-modules/settingsSlice";
import ErrorBoundary from "../ErrorBoundary";
import { DeckyRow, DeckySlider } from "../atoms/DeckyFrontendLib";
import { ClawAutotuneState } from "../../backend/claw";
import t from '../../i18n/i18n';

type Props = {
  disabled?: boolean;
  autotune?: ClawAutotuneState | null; // MSI Claw: the slider is its maximum
};

export const TdpSlider = ({ disabled = false, autotune }: Props) => {
  const [minTdp, maxTdp] = useTdpRange();
  const setTdp = useSetTdp();
  const { tdp } = useSelector(getCurrentTdpInfoSelector);

  return (
    <DeckyRow>
      <ErrorBoundary title="TDP Slider">
        <DeckySlider
          value={tdp}
          label={
            autotune?.enabled
              ? t('CLAW_AUTOTUNE_MAX_TDP', 'Maximum TDP (Watts)')
              : t('TDP_SLIDER_LABEL', 'TDP (Watts)')
          }
          description={
            autotune?.enabled && autotune.running
              ? `${t('CLAW_AUTOTUNE_IN_USE', 'Autotune now uses')} ${autotune.tdp} W`
              : undefined
          }
          min={minTdp}
          max={maxTdp}
          step={1}
          disabled={disabled}
          onChange={(newTdp) => setTdp(newTdp)}
          notchTicksVisible
          showValue
        />
      </ErrorBoundary>
    </DeckyRow>
  );
};
