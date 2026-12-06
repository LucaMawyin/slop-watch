
import { Game, GAME_PHASES, GAME_STATUSES } from "@/lib/types";

export const getStatusBadgeLabel = (
    status: Game["status"],
    phase: Game["game_phase"]
): string | null => {
    
    if (status === GAME_STATUSES.FINAL) {
        switch (phase) {
            case GAME_PHASES.OVERTIME:
                return "FINAL OT";

            case GAME_PHASES.SHOOTOUT:
                return "FINAL SO";

            case GAME_PHASES.EXTRA_TIME:
                return "FINAL AET";

            case GAME_PHASES.PENALTIES:
                return "FINAL PEN";

            default:
                return "FINAL";
        }
    }

    switch (status) {
        case GAME_STATUSES.LIVE:
            switch (phase) {
                case GAME_PHASES.OVERTIME:
                    return "LIVE OT";

                case GAME_PHASES.EXTRA_TIME:
                    return "LIVE ET";

                case GAME_PHASES.SHOOTOUT:
                    return "LIVE SO";

                case GAME_PHASES.PENALTIES:
                    return "LIVE PEN";

                case GAME_PHASES.HALFTIME:
                    return "HALFTIME";

                case GAME_PHASES.INTERMISSION:
                    return "INTERMISSION";

                default:
                    return "LIVE";
            }

        case GAME_STATUSES.POSTPONED:
            return "POSTPONED";

        case GAME_STATUSES.CANCELLED:
            return "CANCELLED";

        case GAME_STATUSES.SUSPENDED:
            return "SUSPENDED";

        default:
            return null;
    }
};
