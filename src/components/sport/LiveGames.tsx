
import { Game } from "@/lib/types";
import FeaturedGameCard from "@/components/FeaturedGameCard";
import Link from "next/link";
import GamesSkeleton from "../GamesSkeleton";

interface LiveGamesProps {
    games: Game[];
    now: number;
    name: string;
    category: string;
    loading: boolean;
}

export default function LiveGames({
    games,
    now,
    name,
    category,
    loading,
}: LiveGamesProps) {

    const liveGames = [...games]
        .filter((game) =>
            game.actual_slop === null &&
            new Date(game.date).getTime() <= now
        )
        .sort((a, b) => {
            const aSlop = a.live_slop ?? a.slop_percentile ?? 0;
            const bSlop = b.live_slop ?? b.slop_percentile ?? 0;

            return bSlop - aSlop;
        })
        .slice(0, 3);

    return (
        <section className="w-full space-y-5">

            <Link 
                href={`/${category}/games`}
                className="
                    group
                    flex
                    gap-4
                    flex-row
                    justify-between
                    hover:no-underline!
                "
            >

                <h2 className="
                    text-2xl 
                    font-bold
                    group-hover:text-white!
                    group-hover:no-underline!
                ">
                    Live {name} Games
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
                <GamesSkeleton count={3} />
            ) : liveGames.length > 0 ? (
                <div className="
                    grid
                    grid-cols-1
                    gap-4
                    lg:grid-cols-3
                ">
                    {liveGames.map((game, index) => (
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
            ) : (
                <div className="
                    rounded-xl
                    border
                    border-zinc-800
                    bg-zinc-900
                    p-8
                    text-center
                ">
                    <p className="font-medium text-white!">
                        No live {name} games.
                    </p>

                    <p className="mt-2 text-sm text-zinc-500">
                        Nothing happening right now. Stay tuned.
                    </p>
                </div>
            )}

        </section>
    );
}
