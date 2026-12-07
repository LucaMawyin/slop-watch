
import { Game, GAME_PHASES, GAME_STATUSES } from "@/lib/types";
import Badge from "@/components/Badge";

const formatPhaseRemaining = (
    seconds: number | null | undefined
) => {
    if (seconds == null || !Number.isFinite(seconds) || seconds < 0) {
        return null;
    }

    const minutes = Math.floor(seconds / 60);
    const remainingSeconds = Math.floor(seconds % 60);

    return `${minutes}:${String(remainingSeconds).padStart(2, "0")}`;
};

export const getStatusBadge = (
    game: Game,
    now: number,
    className?: string,
) => {
    const isFinal =
        game.status === GAME_STATUSES.FINAL ||
        game.actual_slop != null;

    const isLive =
        !isFinal &&
        new Date(game.date).getTime() <= now;

    const isBreak =
        game.status === GAME_STATUSES.LIVE &&
        (
            game.game_phase === GAME_PHASES.INTERMISSION ||
            game.game_phase === GAME_PHASES.HALFTIME
        );

    let label: string | null = null;

    const status = isFinal
        ? GAME_STATUSES.FINAL
        : isLive
            ? GAME_STATUSES.LIVE
            : game.status === GAME_STATUSES.LIVE
                ? GAME_STATUSES.SCHEDULED
                : game.status;

    if (status === GAME_STATUSES.FINAL) {
        switch (game.game_phase) {
            case GAME_PHASES.OVERTIME:
                label = "FINAL OT";
                break;
            case GAME_PHASES.SHOOTOUT:
                label = "FINAL SO";
                break;
            case GAME_PHASES.EXTRA_TIME:
                label = "FINAL AET";
                break;
            case GAME_PHASES.PENALTIES:
                label = "FINAL PEN";
                break;
            default:
                label = "FINAL";
        }
    } else {
        switch (status) {
            case GAME_STATUSES.LIVE: {
                const phaseDetail = game.phase_detail?.trim();

                switch (game.game_phase) {
                    case GAME_PHASES.HALFTIME:
                        label = "HALFTIME";
                        break;

                    case GAME_PHASES.INTERMISSION:
                        label = "INTERMISSION";
                        break;

                    default:
                        label = phaseDetail
                            ? `${phaseDetail.toUpperCase()}`
                            : "LIVE";
                        break;
                }

                break;
            }

            case GAME_STATUSES.POSTPONED:
                label = "POSTPONED";
                break;
            case GAME_STATUSES.CANCELLED:
                label = "CANCELLED";
                break;
            case GAME_STATUSES.SUSPENDED:
                label = "SUSPENDED";
                break;
        }
    }

    const phaseRemaining = formatPhaseRemaining(
        game.phase_remaining
    );

    if (!label) return null;

    return (
        <Badge
            title={label}
            x={2}
            y={0.5}
            className={`
                rounded-md 
                w-fit 
                gap-1.5!
                whitespace-nowrap
                ${className}
            `}
            bgColour={
                isBreak
                    ? "bg-zinc-800"
                    : isLive
                        ? "bg-green-950"
                        : isFinal
                            ? "bg-sky-950"
                            : "bg-zinc-800"
            }
            textColour={
                isBreak
                    ? "text-zinc-200"
                    : isLive
                        ? "text-green-400"
                        : isFinal
                            ? "text-sky-400"
                            : "text-zinc-300"
            }
            borderColour={
                isBreak
                    ? "border-zinc-600"
                    : isLive
                        ? "border-green-800"
                        : isFinal
                            ? "border-sky-800"
                            : "border-zinc-700"
            }
        >
            {isBreak ? (
                <span className="flex items-center">
                    <span className="h-2.5 w-0.5 rounded-full bg-zinc-400" />
                    <span className="ml-0.5 h-2.5 w-0.5 rounded-full bg-zinc-400" />
                </span>
            ) : isLive ? (
                <span className="flex items-center gap-1.5">
                    <span className="
                        h-1.5
                        w-1.5
                        animate-pulse
                        rounded-full
                        bg-green-400
                    " />
                    {phaseRemaining != null && (
                        <>
                            <span className="tabular-nums">
                                {phaseRemaining}
                            </span>
                            &bull;
                        </>

                    )}
                    
                </span>
            ) : null}
        </Badge>
    );
};
