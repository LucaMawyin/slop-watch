"use client";

import { useEffect, useRef, useState } from "react";
import type { Game } from "@/lib/types";
import HomeStats from "@/components/HomeStats";
import FeaturedGames from "@/components/FeaturedGames";
import LeagueGrid from "@/components/LeagueGrid";
import UpcomingGames from "@/components/UpcomingGames";
import { useNotifications } from "@/components/NotificationProvider";
import { AlertCircle, RefreshCw } from "lucide-react";

export default function Home() {
    const [games, setGames] = useState<Game[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    const { dismissAll } = useNotifications();

    const fetchLiveScores = async (
        liveGames: Game[],
        signal: AbortSignal
    ): Promise<{
        game: Game;
        updatedGame: Partial<Game>;
    }[]> => {
        const results: {
            game: Game;
            updatedGame: Partial<Game>;
        }[] = [];

        let nextIndex = 0;

        const worker = async () => {
            while (nextIndex < liveGames.length) {
                if (signal.aborted) return;

                const game = liveGames[nextIndex++];

                try {
                    const params = new URLSearchParams({
                        league: game.league,
                        date: game.date,
                    });

                    const response = await fetch(
                        `${process.env.NEXT_PUBLIC_API_URL}/api/game/${game.game_id}/score?${params}`,
                        {
                            cache: "no-store",
                            signal,
                        }
                    );

                    if (!response.ok) {
                        throw new Error(
                            `Failed to fetch score for ${game.game_id}`
                        );
                    }

                    const updatedGame: Partial<Game> =
                        await response.json();

                    results.push({
                        game,
                        updatedGame,
                    });

                } catch (error) {
                    if (
                        error instanceof Error &&
                        error.name !== "AbortError"
                    ) {
                        console.error(
                            `Score request failed for game ${game.game_id}:`,
                            error
                        );
                    }
                }
            }
        };

        await Promise.all(
            Array.from(
                { length: Math.min(3, liveGames.length) },
                () => worker()
            )
        );

        return results;
    };

    const gamesRef = useRef<Game[]>([]);
    const [retryKey, setRetryKey] = useState<number>(0);

    useEffect(() => {
        gamesRef.current = games;
    }, [games]);

    useEffect(() => {
        return () => {
            dismissAll();
        };
    }, [dismissAll]);

    useEffect(() => {
        const controller = new AbortController();

        let currentVersion: string | null = null;
        let initialLoad = true;

        const loadGames = async (checkVersion = true) => {
            try {
                let version: string | null = null;

                // Only check the version during background updates
                if (checkVersion) {
                    const versionResponse = await fetch(
                        `${process.env.NEXT_PUBLIC_API_URL}/api/version`,
                        {
                            cache: "no-store",
                            signal: controller.signal,
                        }
                    );

                    if (!versionResponse.ok) {
                        throw new Error("Failed to check data version.");
                    }

                    const result = await versionResponse.json() as any;
                    version = String(result.version);

                    if (currentVersion === version) return;
                }

                const today = new Date();

                const start = new Date(today);
                start.setDate(start.getDate() - 1);

                const end = new Date(today);
                end.setDate(end.getDate() + 1);

                const formatDate = (date: Date) =>
                    `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;

                const params = new URLSearchParams({
                    start: formatDate(start),
                    end: formatDate(end),
                });

                // Fetch games directly using the backend's active dataset version
                const response = await fetch(
                    `${process.env.NEXT_PUBLIC_API_URL}/api/games?${params}`,
                    {
                        cache: "no-store",
                        signal: controller.signal,
                    }
                );

                if (!response.ok) {
                    throw new Error("Failed to load games.");
                }

                const data: Game[] = await response.json();

                if (controller.signal.aborted) return;

                if (version !== null) {
                    currentVersion = version;
                }

                setGames(data);
                setError(null);

            } catch (err) {
                if (err instanceof Error && err.name === "AbortError") {
                    return;
                }

                console.error("Failed to load games:", err);

                if (initialLoad) {
                    setError(
                        err instanceof Error
                            ? err.message
                            : "Something went wrong."
                    );
                }
            } finally {
                if (initialLoad && !controller.signal.aborted) {
                    initialLoad = false;
                    setLoading(false);
                }
            }
        };

        // Load games immediately without waiting for a version check
        loadGames(false);

        // Check for new games every minute
        const interval = setInterval(
            () => loadGames(true),
            60 * 1000
        );

        return () => {
            controller.abort();
            clearInterval(interval);
        };
    }, [retryKey]);

    useEffect(() => {
        if (loading || games.length === 0) return;

        const controller = new AbortController();

        let updating = false;

        const updateLiveGames = async () => {
            if (updating) return;

            updating = true;

            try {
                const now = Date.now();

                // Only check live, completed, or starting games
                const liveGames = gamesRef.current
                    .filter((game) => {
                        const age = now - new Date(game.date).getTime();

                        return (
                            game.actual_slop == null &&
                            age >= 0
                        );
                    })
                    .sort(
                        (a, b) =>
                            (b.slop_percentile ?? 0) -
                            (a.slop_percentile ?? 0)
                    )
                    .slice(0, 3);

                const results = await fetchLiveScores(
                    liveGames,
                    controller.signal
                );

                if (controller.signal.aborted) return;

                setGames((current) =>
                    current.map((game) => {
                        const result = results.find(
                            (item) =>
                                String(item.game.game_id) === String(game.game_id) &&
                                item.game.league === game.league
                        );

                        if (!result) return game;

                        return {
                            ...game,
                            ...Object.fromEntries(
                                Object.entries(result.updatedGame).map(([key, value]) => [
                                    key,
                                    value ?? game[key as keyof Game],
                                ])
                            ),
                        };
                    })
                );

            } catch (error) {
                if (
                    error instanceof Error &&
                    error.name !== "AbortError"
                ) {
                    console.error("Failed to update live scores:", error);
                }
            } finally {
                updating = false;
            }
        };

        // Fetch scores immediately then every minute
        updateLiveGames();

        const interval = setInterval(
            updateLiveGames,
            30 * 1000
        );

        return () => {
            controller.abort();
            clearInterval(interval);
        };
    }, [games.length, loading]);

    const [now, setNow] = useState(() => Date.now());

    useEffect(() => {
        const syncTime = () => setNow(Date.now());

        syncTime();

        const interval = setInterval(syncTime, 30 * 1000);

        return () => clearInterval(interval);
    }, []);

    return (
        <div className="
            mx-auto
            w-full
            max-w-7xl
            space-y-10
            p-6
            text-white
        ">
            <section className="
                flex
                flex-col
                gap-3
                border-b
                border-zinc-800
                pb-8
            ">
                <h1 className="text-4xl font-bold tracking-tight sm:text-5xl">
                    Slop Watch
                </h1>

                <p className="max-w-xl text-zinc-400">
                    Some games are worth watching.
                    Some games are pure slop.
                    Find out which is which.
                </p>

                <a
                    href="/docs"
                    className="
                        inline-flex 
                        w-fit 
                        items-center 
                        gap-1 
                        text-sm 
                        font-medium 
                        text-zinc-500 
                        transition 
                        hover:text-white!
                    "
                >
                    Learn about Slop Watch
                    <span aria-hidden="true">→</span>
                </a>
            </section>

            {error && games.length === 0 ? (
                <div className="
                    flex
                    w-full
                    items-center
                    justify-center
                    px-6
                    py-12
                    text-white
                ">
                    <div className="w-full max-w-md text-center">
                        <div className="
                            mx-auto
                            mb-5
                            flex
                            h-16
                            w-16
                            items-center
                            justify-center
                            rounded-full
                            bg-red-500/10
                        ">
                            <AlertCircle className="h-8 w-8 text-red-400" />
                        </div>

                        <h2 className="text-2xl font-bold tracking-tight">
                            Unable to Load Games
                        </h2>

                        <p className="mt-3 text-sm leading-relaxed text-gray-400">
                            We couldn't load the games right now.
                            Please check your connection and try again.
                        </p>

                        <button
                            type="button"
                            onClick={() => {
                                setError(null);
                                setLoading(true);
                                setRetryKey((current) => current + 1);
                            }}
                            className="
                                mt-7
                                inline-flex
                                items-center
                                gap-2
                                rounded-lg
                                bg-white
                                px-5
                                py-3
                                text-sm
                                font-semibold
                                text-black
                                transition
                                hover:bg-gray-200
                            "
                        >
                            <RefreshCw className="h-4 w-4" />
                            Try Again
                        </button>
                    </div>
                </div>
            ) : (
                <>
                    <HomeStats 
                        games={games} 
                        now={now} 
                        loading={loading}
                    />
                    <FeaturedGames 
                        games={games} 
                        now={now} 
                        loading={loading}
                    />
                    <UpcomingGames 
                        games={games} 
                        now={now} 
                        loading={loading}
                        gameSkeletonWrapperClassName="xl:grid-cols-3!"
                    />
                    <LeagueGrid />
                </>
            )}
        </div>
    );
}