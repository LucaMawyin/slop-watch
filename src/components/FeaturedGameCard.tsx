"use client";

import { Game, GAME_PHASES, GAME_STATUSES } from "@/lib/types";
import Link from "next/link";
import Badge from "@/components/Badge";
import ProgressCircle from "@/components/ProgressCircle";
import { getSlopBadge } from "@/lib/getSlopBadge";
import { getHeatColour } from "@/lib/getHeatColour";
import { slugify } from "@/lib/slugify";
import { leagues } from "@/lib/leagues";
import AddToCalendar from "@/components/AddToCalendar";
import { useRouter } from "next/navigation";
import TeamLogo from "./TeamLogo";
import { getLocalDate } from "@/lib/getLocalDate";

interface FeaturedGameCardProps {
    game: Game;
    now: number;
    className?: string;
    style?: React.CSSProperties;
}

export default function FeaturedGameCard({
    game,
    now,
    className = "",
    style,
}: FeaturedGameCardProps) {
    const router = useRouter();

    const slop = game.slop_percentile;
    const watchability = game.watchability_percentile;

    const slopColour =
        slop !== null ? getHeatColour(slop) : "transparent";

    const watchabilityColour =
        watchability !== null
            ? getHeatColour(1 - watchability)
            : "transparent";

    const badge =
        slop !== null &&
        watchability !== null &&
        Number.isFinite(slop) &&
        Number.isFinite(watchability)
            ? getSlopBadge(slop, watchability)
            : null;

    const currentLeague = leagues.find(
        (item) => item.id === game.league
    )?.id;

    const leagueName = leagues.find(
        (item) => item.id === game.league
    )?.name;

    const isFinal =
        game.status === GAME_STATUSES.FINAL ||
        game.actual_slop != null;
        
    const isLive = (
        game.status === GAME_STATUSES.LIVE &&
        !isFinal &&
        new Date(game.date).getTime() <= now        
    );

    const showScores =
        new Date(game.date).getTime() <= now || 
        isLive ||
        isFinal;

    const getStatusBadgeLabel = () => {
        const status = isFinal
            ? GAME_STATUSES.FINAL
            : game.status;
        const phase = game.game_phase;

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
            case GAME_STATUSES.SCHEDULED:
                return "SCHEDULED";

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

    const statusBadgeLabel = getStatusBadgeLabel();

    const gameUrl = `/${game.league}/preview/${game.game_id}?date=${getLocalDate(game.date)}`;

    return (
        <div
            role="link"
            tabIndex={0}
            onClick={() => window.open(gameUrl, "_blank", "noopener,noreferrer")}
            onKeyDown={(e) => {
                if (e.key === "Enter") {
                    router.push(gameUrl);
                }
            }}
            style={style}
            className={`
                flex
                flex-col
                rounded-xl
                border
                border-zinc-800
                bg-zinc-900
                p-5
                transition
                hover:border-zinc-700
                hover:bg-zinc-800/70
                hover:-translate-y-1
                duration-250
                cursor-pointer
                ${className}
            `}
        >
            {/* Header */}
            <div className="flex justify-between pb-3">
                <div className="max-w-1/2 text-sm text-zinc-400">
                    {new Date(game.date).toLocaleString([], {
                        weekday: "short",
                        month: "short",
                        day: "numeric",
                        year: "numeric",
                        hour: "numeric",
                        minute: "2-digit",
                    })}
                </div>

                {statusBadgeLabel ? (
                    <Badge
                        title={statusBadgeLabel}
                        x={2}
                        y={0.5}
                        className="rounded-md"
                        bgColour={
                            isLive
                                ? "bg-green-950"
                                : isFinal
                                    ? "bg-sky-950"
                                    : "bg-zinc-800"
                        }
                        textColour={
                            isLive
                                ? "text-green-400"
                                : isFinal
                                    ? "text-sky-400"
                                    : "text-zinc-300"
                        }
                        borderColour={
                            isLive
                                ? "border-green-800"
                                : isFinal
                                    ? "border-sky-800"
                                    : "border-zinc-700"
                        }
                    >
                        {isLive && (
                            <span className="
                                h-1.5
                                w-1.5
                                animate-pulse
                                rounded-full
                                bg-green-400
                            " />
                        )}
                    </Badge>
                ) : badge && (
                    <Badge
                        title={badge.title}
                        x={3}
                        y={1}
                        colour={badge.colour}
                    />
                )}
            </div>

            {/* League */}
            {currentLeague && (
                <div className="
                    flex
                    flex-row
                    items-center
                    justify-between
                    gap-2
                    mb-3 
                    text-lg 
                    font-semibold 
                    text-white
                ">
                    <Link
                        href={`/${currentLeague}`}
                        onClick={(e) => e.stopPropagation()}
                        className="hover:text-zinc-300"
                    >
                        {leagueName}
                    </Link>

                    {(isLive || isFinal) && badge && (
                        <Badge
                            title={badge.title}
                            x={3}
                            y={1}
                            colour={badge.colour}
                        />
                    )}
                </div>
            )}

            <div className="
                flex
                flex-col
                justify-center
                items-center
                max-w-full
                text-center
            ">

                {game.season_type === 1 && (
                    <div className="mb-1 text-xs text-zinc-500 tracking-wide">
                        PRESEASON
                    </div>
                )}
                
                {/* Teams */}
                <div className="
                    flex 
                    justify-between
                    gap-4
                    w-full
                ">
                    <div className="
                        w-1/2 
                        min-w-0
                        flex
                        flex-col
                        items-center
                        gap-1
                    ">
                        <div className="mb-1 text-xs text-zinc-500">
                            HOME
                        </div>

                        <Link
                            href={`/${game.league}/teams/${slugify(game.home_name)}?id=${game.home_id}`}
                            target="_blank"
                            onClick={(e) => e.stopPropagation()}
                            className="
                                min-w-0
                                w-full
                                flex
                                flex-1
                                flex-col
                                items-center
                                justify-center
                                gap-1
                                text-center
                                text-xl
                                font-semibold
                                link
                            "
                        >
                            <span className="
                                block 
                                w-full 
                                min-w-0 
                                whitespace-normal 
                                wrap-normal
                                truncate
                            ">
                                {game.home_name}
                            </span>
                            
                            <TeamLogo
                                league={game.league}
                                teamId={game.home_id}
                                teamName={game.home_name}
                            />
                        </Link>

                        {showScores && (
                            <div className="text-3xl font-semibold">
                                {game.home_score ?? "-"}
                            </div>
                        )}
                    </div>

                    <div className="
                        w-1/2 
                        min-w-0
                        flex
                        flex-col
                        items-center
                        gap-1
                    ">
                        <div className="mb-1 text-xs text-zinc-500">
                            AWAY
                        </div>

                        <Link
                            href={`/${game.league}/teams/${slugify(game.away_name)}?id=${game.away_id}`}
                            target="_blank"
                            onClick={(e) => e.stopPropagation()}
                            className="
                                min-w-0
                                w-full
                                flex
                                flex-1
                                flex-col
                                items-center
                                justify-center
                                gap-1
                                text-center
                                text-xl
                                font-semibold
                                link
                            "
                        >
                            <span className="
                                block 
                                w-full 
                                min-w-0 
                                whitespace-normal 
                                wrap-normal
                                truncate
                            ">
                                {game.away_name}
                            </span>

                            <TeamLogo
                                league={game.league}
                                teamId={game.away_id}
                                teamName={game.away_name}
                            />
                        </Link>

                        {showScores && (
                            <div className="text-3xl font-semibold">
                                {game.away_score ?? "-"}
                            </div>
                        )}
                    </div>
                </div>
            </div>



            {/* Venue and Statistics */}
            <div className="my-auto">
                <div className="my-3 text-center text-sm text-zinc-500">
                    {game.venue_full_name}
                </div>

                <div className="
                    mb-6
                    flex
                    flex-wrap
                    justify-evenly
                    border-t
                    border-zinc-800
                    pt-4
                    text-center
                ">
                    {/* Slop */}
                    <div>
                        <div className="text-xs text-zinc-500">
                            SLOP SCORE
                        </div>

                        <div className="relative mx-auto mt-3 h-24 w-24">
                            {slop !== null ? (
                                <>
                                    <ProgressCircle
                                        progress={slop}
                                        progressColour={slopColour}
                                    />

                                    <div
                                        className="
                                            absolute
                                            inset-0
                                            flex
                                            items-center
                                            justify-center
                                            text-xl
                                            font-bold
                                        "
                                        style={{ color: slopColour }}
                                    >
                                        {(slop * 100).toFixed(1)}%
                                    </div>
                                </>
                            ) : (
                                <div className="
                                    flex
                                    h-full
                                    items-center
                                    justify-center
                                    text-xl
                                    font-bold
                                    text-zinc-500
                                ">
                                    —
                                </div>
                            )}
                        </div>
                    </div>

                    {/* Watchability */}
                    <div>
                        <div className="text-xs text-zinc-500">
                            WATCHABILITY
                        </div>

                        <div className="relative mx-auto mt-3 h-24 w-24">
                            {watchability !== null ? (
                                <>
                                    <ProgressCircle
                                        progress={watchability}
                                        progressColour={watchabilityColour}
                                    />

                                    <div
                                        className="
                                            absolute
                                            inset-0
                                            flex
                                            items-center
                                            justify-center
                                            text-xl
                                            font-bold
                                        "
                                        style={{ color: watchabilityColour }}
                                    >
                                        {(watchability * 100).toFixed(1)}%
                                    </div>
                                </>
                            ) : (
                                <div className="
                                    flex
                                    h-full
                                    items-center
                                    justify-center
                                    text-xl
                                    font-bold
                                    text-zinc-500
                                ">
                                    —
                                </div>
                            )}
                        </div>
                    </div>
                </div>
            </div>

            {/* Actions */}
            <div className="space-y-4">
                <Link
                    href={gameUrl}
                    onClick={(e) => e.stopPropagation()}
                    target="_blank"
                    className="
                        block
                        w-full
                        rounded-lg
                        bg-zinc-200
                        px-4
                        py-2
                        text-center
                        text-sm
                        font-medium
                        text-zinc-900!
                        transition
                        hover:bg-white
                        no-underline!
                    "
                >
                    View Game
                </Link>

                    {game.actual_slop == null &&
                        new Date(game.date).getTime() > now && (
                        <div onClick={(e) => e.stopPropagation()}>
                            <AddToCalendar game={game} />
                        </div>
                    )
                }
            </div>
        </div>
    );
}