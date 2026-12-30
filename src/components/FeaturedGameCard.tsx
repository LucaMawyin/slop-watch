"use client";

import { Game, GAME_PHASES, GAME_STATUSES } from "@/lib/types";
import Link from "next/link";
import Badge from "@/components/Badge";
import { getSlopBadge } from "@/lib/getSlopBadge";
import { getHeatColour } from "@/lib/getHeatColour";
import { slugify } from "@/lib/slugify";
import { leagues } from "@/lib/leagues";
import AddToCalendar from "@/components/AddToCalendar";
import { useRouter } from "next/navigation";
import TeamLogo from "./TeamLogo";
import { getLocalDate } from "@/lib/getLocalDate";
import { getStatusBadge } from "@/lib/getStatusBadgeLabel";
import ProgressLine from "./ProgressLine";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { formatRecord } from "@/lib/formatRecord";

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

    const homeWon =
        isFinal && (game.home_score ?? 0) > (game.away_score ?? 0);

    const awayWon =
        isFinal && (game.away_score ?? 0) > (game.home_score ?? 0);

    const homeLeading =
        isLive && (game.home_score ?? 0) > (game.away_score ?? 0);

    const awayLeading =
        isLive && (game.away_score ?? 0) > (game.home_score ?? 0);

    const showScores = isLive || isFinal;

    const statusBadgeClassName = `
        mt-auto
        text-[14px]
        mb-1.5
    `;
    const statusBadge = getStatusBadge(game, now, statusBadgeClassName);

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
                gap-2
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

            {/* HEADER */}
            <div className="
                flex
                flex-row
                w-full
                justify-between
                gap-4
                mb-auto
            ">   

                <div className="
                    flex
                    flex-col
                    gap-2
                    min-w-0
                ">
                    {/* DATE */}
                    <div className="text-sm text-zinc-400 mt-1">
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


                    {/* VENUE */}
                    <div className="text-sm text-zinc-500 mb-1">
                        {game.venue_full_name}
                    </div>

                    {statusBadge && (
                        statusBadge
                    )}
                </div>

                <div className="
                    flex
                    flex-col
                    gap-2
                    items-end
                    text-end
                ">

                    {/* LEAGUE */}
                    <Link
                        href={`/${currentLeague}`}
                        onClick={(e) => e.stopPropagation()}
                        className="
                            link
                            font-semibold
                            text-lg
                            pr-0.5
                            text-nowrap
                        "
                    >
                        {leagueName}
                    </Link>

                    {badge && (
                        <Badge
                            title={badge.title}
                            x={2}
                            y={0.75}
                            colour={badge.colour}
                            className="rounded-md text-nowrap"
                        />
                    )}

                    {(game.season_type === 1 || game.season_type === 3) && (statusBadge) && (
                        <div className="text-xs text-zinc-500 tracking-wide mt-1">
                            {game.season_type === 1 ? "PRESEASON" : "PLAYOFFS"}
                        </div>
                    )}
                </div>
            </div>

            {(game.season_type === 1 || game.season_type === 3) && (!statusBadge) && (
                <div className="text-xs text-zinc-500 tracking-wide self-center">
                    {game.season_type === 1 ? "PRESEASON" : "PLAYOFFS"}
                </div>
            )}


            {/* HOME TEAM & SCORE */}
            <div className="
                flex 
                justify-between 
                items-center 
                gap-2
                text-xl
                font-semibold
            ">
                <Link 
                    href={`/${game.league}/teams/${slugify(game.home_name)}?id=${game.home_id}`}
                    target="_blank"
                    onClick={(e) => e.stopPropagation()}
                    className="
                        group
                        flex
                        flex-row
                        items-center
                        gap-3
                        link
                        min-w-0
                    "
                >
                    <TeamLogo
                        league={game.league}
                        teamId={game.home_id}
                        teamName={game.home_name}
                        className="
                            h-10
                            w-10
                        "
                    />
                    <span className={`
                        truncate
                        text-nowrap
                        ${awayWon 
                            ? "text-zinc-500 group-hover:text-blue-400 group-active:text-blue-600" 
                            : ""
                        }
                    `}>
                        {game.home_name}
                    </span>
                </Link>
                
                {showScores 
                    ? (
                        <div className="flex items-center justify-end gap-1">
                            <span className={awayWon ? "text-zinc-500" : ""}>
                                {game.home_score}
                            </span>
                            <span className="flex w-4.5 shrink-0 justify-center">
                                {(homeWon || homeLeading) && (
                                    <ChevronLeft
                                        size={18}
                                        className={`
                                            ${homeWon ? "text-white" : "text-green-400"}
                                            ${isLive && homeLeading ? "live-chevron" : ""}
                                        `}
                                    />
                                )}
                            </span>
                        </div>
                    )
                    : (
                        <span className="flex items-center text-sm text-zinc-500 text-nowrap">
                            {formatRecord(game, "home")}
                        </span>
                    )
                }
            </div>

            {/* AWAY TEAM & SCORE */}
            <div className="
                flex 
                justify-between 
                items-center 
                gap-2
                text-xl
                font-semibold
            ">
                <Link 
                    href={`/${game.league}/teams/${slugify(game.away_name)}?id=${game.away_id}`}
                    target="_blank"
                    onClick={(e) => e.stopPropagation()}
                    className="
                        group
                        flex
                        flex-row
                        items-center
                        gap-3
                        link
                        min-w-0
                    "
                >
                    <TeamLogo
                        league={game.league}
                        teamId={game.away_id}
                        teamName={game.away_name}
                        className="
                            h-10
                            w-10
                        "
                    />
                    <span className={`
                        truncate
                        text-nowrap
                        ${homeWon 
                            ? "text-zinc-500 group-hover:text-blue-400 group-active:text-blue-600" 
                            : ""
                        }
                    `}>
                        {game.away_name}
                    </span>
                </Link>

                {showScores 
                    ? (
                        <div className="flex items-center justify-end gap-1">
                            <span className={homeWon ? "text-zinc-500" : ""}>
                                {game.away_score}
                            </span>
                            <span className="flex w-4.5 shrink-0 justify-center">
                                {(awayWon || awayLeading) && (
                                    <ChevronLeft
                                        size={18}
                                        className={`
                                            ${awayWon ? "text-white" : "text-green-400"}
                                            ${isLive && awayLeading ? "live-chevron" : ""}
                                        `}
                                    />
                                )}
                            </span>
                        </div>
                    )
                    : (
                        <span className="flex items-center text-sm text-zinc-500 text-nowrap">
                            {formatRecord(game, "away")}
                        </span>
                    )
                }
            </div>


            {/* SLOP */}
            <div className="
                flex
                flex-row
                w-full
                items-center
                justify-center
                gap-2
                mt-auto
            ">  
                <span className="text-xs text-zinc-500 text-nowrap mr-3.25">
                    SLOP SCORE
                </span>
                {slop !== null ? (
                    <>
                        <ProgressLine
                            progress={slop}
                            progressColour={slopColour}
                        />

                        <div
                            className="
                                flex
                                items-center
                                justify-center
                                text-sm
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

            {/* WATCHABILITY */}
            <div className="
                flex
                flex-row
                w-full
                items-center
                justify-center
                gap-2
                mb-2
            ">  
                <span className="text-xs text-zinc-500">
                    WATCHABILITY 
                </span>
                {watchability !== null ? (
                    <>
                        <ProgressLine
                            progress={watchability}
                            progressColour={watchabilityColour}
                        />

                        <div
                            className="
                                flex
                                items-center
                                justify-center
                                text-sm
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


            {/* Actions */}
            <div className="flex flex-row gap-2 mt-auto">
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