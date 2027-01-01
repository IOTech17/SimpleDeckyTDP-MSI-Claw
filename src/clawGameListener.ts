// Tells the backend which game runs, for Autotune. Separate from
// currentGameInfoListener, whose id also encodes the charger state.
import { setClawGame } from "./backend/claw";
import {
  extractCurrentGameInfo,
  GAME_INFO_POLL_INTERVAL_MS,
} from "./utils/constants";

export const clawGameListener = () => {
  let sentId: string | undefined;

  const intervalId = window.setInterval(() => {
    const { id, displayName } = extractCurrentGameInfo();
    if (id === sentId) return;
    sentId = id;
    setClawGame(id, displayName).catch(() => {
      sentId = undefined; // try again on the next tick
    });
  }, GAME_INFO_POLL_INTERVAL_MS);

  return () => window.clearInterval(intervalId);
};
