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
import { getStatusBadge } from "@/lib/getStatusBadgeLabel";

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

    const isLive =
        !isFinal &&
        new Date(game.date).getTime() <= now;

    const showScores = isLive || isFinal;

    const statusBadge = getStatusBadge(game, now);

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
            <div className="flex justify-between pb-3 gap-4">
                <div className="max-w-1/2 text-sm text-zinc-400">
                    <span>
                        {new Date(game.date).toLocaleDateString([], {
                            weekday: "short",
                            month: "short",
                            day: "numeric",
                            year: "numeric",
                        })}
                    </span>
                    {" at "}
                    <span className="whitespace-nowrap">
                        {new Date(game.date).toLocaleTimeString([], {
                            hour: "numeric",
                            minute: "2-digit",
                        })}
                    </span>
                </div>

                {statusBadge ? (
                    statusBadge
                ) : badge && (
                    <Badge
                        title={badge.title}
                        x={2}
                        y={0.75}
                        colour={badge.colour}
                        className="rounded-md"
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
                    gap-4
                    mb-3 
                    text-lg 
                    font-semibold 
                    text-white
                ">
                    <Link
                        href={`/${currentLeague}`}
                        onClick={(e) => e.stopPropagation()}
                        className="hover:text-zinc-300 link"
                    >
                        {leagueName}
                    </Link>

                    {(isLive || isFinal) && badge && (
                        <Badge
                            title={badge.title}
                            x={2}
                            y={0.75}
                            colour={badge.colour}
                            className="rounded-md"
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

                {(game.season_type === 1 || game.season_type === 3) && (
                    <div className="text-xs text-zinc-500 tracking-wide">
                        {game.season_type === 1 ? "PRESEASON" : "PLAYOFFS"}
                    </div>
                )}
                
                {/* Teams */}
                <div className="
                    flex 
                    justify-between
                    gap-4
                    w-full
                    my-3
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
                                max-w-full
                                flex
                                flex-col
                                flex-1
                                items-center
                                justify-center
                                gap-1
                                text-center
                                text-xl
                                font-semibold
                                link
                            "
                        >
                            <div className="
                                flex
                                flex-1
                                items-center
                                justify-center
                                min-w-0
                                w-full
                            ">
                                <span className="
                                    block
                                    w-full
                                    min-w-0
                                    whitespace-normal 
                                    truncate
                                ">
                                    {game.home_name}
                                </span>                                
                            </div>

                            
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
                                max-w-full
                                flex
                                flex-col
                                flex-1
                                items-center
                                justify-center
                                gap-1
                                text-center
                                text-xl
                                font-semibold
                                link
                            "
                        >
                            <div className="
                                flex
                                flex-1
                                items-center
                                justify-center
                                min-w-0
                                w-full
                            ">
                                <span className="
                                    block
                                    w-full
                                    min-w-0
                                    whitespace-normal 
                                    truncate
                                ">
                                    {game.away_name}
                                </span>                                
                            </div>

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
            <div className="flex flex-row gap-2">
                <Link
                    href={gameUrl}
                    onClick={(e) => e.stopPropagation()}
                    target="_blank"
                    className="
                        block
                        flex-1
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
                    "
                >
                    View Game
                </Link>

                {(game.actual_slop == null && new Date(game.date).getTime() > now) && (

                    <div 
                        onClick={(e) => e.stopPropagation()}
                        className="w-1/2"
                    >
                        <AddToCalendar game={game} />
                    </div>
                )}
            </div>
        </div>
    );
}