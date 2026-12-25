import { Game } from "@/lib/types";
import FeaturedGameCard from "./FeaturedGameCard";
import Link from "next/link";
import GamesSkeleton from "./GamesSkeleton";

interface FeaturedGamesProps {
    games: Game[];
    now: number;
}

export default function FeaturedGames(props : {
    games: Game[],
    now: number,
    loading: boolean,
}) {

    const featuredGames = [...props.games]
        .filter((game) =>
            game.actual_slop == null &&
            new Date(game.date).getTime() <= props.now
        )
        .sort((a, b) => {
            const aSlop = a.live_slop ?? a.slop_percentile ?? 0;
            const bSlop = b.live_slop ?? b.slop_percentile ?? 0;

            return bSlop - aSlop;
        })
        .slice(0, 3);

    return (
        <section className="space-y-5">

            {/* Section heading */}
            <Link 
                href="/games"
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
                    Live Slop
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

            {props.loading ? (

                <GamesSkeleton 
                    count={3}
                    wrapperClassName="xl:grid-cols-3!"
                />
            ) : (

                /* Featured games */
                featuredGames.length > 0 ? (
                    <div className="
                        grid
                        grid-cols-1
                        gap-4
                        lg:grid-cols-3
                    ">
                        {featuredGames.map((game, index) => (
                            <FeaturedGameCard
                                key={`${game.league}-${game.game_id}`}
                                game={game}
                                now={props.now}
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
                        <span className="font-medium">
                            No live slop detected.
                        </span>

                        <p className="mt-2 text-sm text-zinc-500">
                            Nothing happening right now. Stay tuned.
                        </p>
                    </div>
                )                
            )}

        </section>
    );
}
