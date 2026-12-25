"use client";

import { useMemo } from "react";
import Link from "next/link";
import type { Game } from "@/lib/types";
import FeaturedGameCard from "./FeaturedGameCard";
import GamesSkeleton from "./GamesSkeleton";

interface UpcomingGamesProps {
    games: Game[];
    now: number;
    category?: string;
    loading?: boolean;
    name?: string;
    gameSkeletonWrapperClassName?: string;
    gamesWrapperClassName?: string;
}

export default function UpcomingGames({
    games,
    now,
    category,
    loading = false,
    name,
    gameSkeletonWrapperClassName,
    gamesWrapperClassName,
}: UpcomingGamesProps) {
    const upcomingGames = useMemo(() => {
        return games
            .filter((game) => {
                const date = new Date(game.date).getTime();
                return Number.isFinite(date) && date > now;
            })
            .sort(
                (a, b) =>
                    new Date(a.date).getTime() -
                    new Date(b.date).getTime()
            )
            .slice(0, 6);
    }, [games, now]);

    return (
        <section className="space-y-5 w-full">

            <Link 
                href={category ? `/${category}/games` : "/games"}
                className="
                    group
                    flex
                    gap-4
                    flex-row
                    justify-between
                "
            >

                <h2 className="
                    text-2xl 
                    font-bold
                    group-hover:text-white!
                ">
                    Upcoming{name ? ` ${name}` : ""} Games
                </h2>

                <div
                    
                    className="
                        mt-1.5
                        shrink-0
                        text-sm
                        font-medium
                        transition
                        group-hover:underline!
                    "
                >
                    View All →
                </div>
            </Link>

            {loading ? (
                <GamesSkeleton 
                    count={8}
                    wrapperClassName={gameSkeletonWrapperClassName}
                    live={false}
                />
            ) : upcomingGames.length === 0 ? (
                <div className="
                    rounded-xl
                    border
                    border-zinc-800
                    bg-zinc-900
                    p-8
                    text-center
                ">
                    <span className="font-medium">
                        No upcoming games found
                    </span>

                    <p className="mt-1 text-sm text-zinc-500">
                        Check back when more games are scheduled.
                    </p>
                </div>
            ) : (
                <div className={`
                    grid
                    grid-cols-1
                    gap-4
                    md:grid-cols-2
                    lg:grid-cols-3
                    ${gamesWrapperClassName}
                `}>
                    {upcomingGames.map((game, index) => (
                        <FeaturedGameCard
                            key={`${game.league}-${game.game_id}`}
                            game={game}
                            now={now}
                            className="game-fade-up"
                            style={{
                                animationDelay: `${Math.min(index * 50, 400)}ms`,
                            }}
                        />
                    ))}
                </div>
            )}
        </section>
    );
}