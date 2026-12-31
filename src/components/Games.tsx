"use client";

import { Game, LiveScore } from "@/lib/types";
import Link from "next/link";
import {
    Suspense,
    useCallback,
    useEffect,
    useLayoutEffect,
    useRef,
    useState,
} from "react";
import { useRouter, useSearchParams, useParams } from "next/navigation";
import DayPickerClient from "@/components/DayPicker";
import GamesSkeleton from "@/components/GamesSkeleton";
import { AlertCircle, ChevronDown, ChevronLeft, ChevronRight, RefreshCw, SlidersHorizontal, X } from "lucide-react";
import { leagues } from "@/lib/leagues";
import { slugify } from "@/lib/slugify";
import useSwipeNavigation from "@/lib/useSwipeNavigation";
import FeaturedGameCard from "./FeaturedGameCard";

function GamesContent() {

    const formatDate = (date: Date) =>
        `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;

    const [games, setGames] = useState<Game[]>([]);
    const [retryKey, setRetryKey] = useState<number>(0);

    const [previousGames, setPreviousGames] = useState<Game[]>([]);
    const [nextGames, setNextGames] = useState<Game[]>([]);

    const [previousGamesKey, setPreviousGamesKey] = useState<string | null>(null);
    const [nextGamesKey, setNextGamesKey] = useState<string | null>(null);

    const [previousLoading, setPreviousLoading] = useState(true);
    const [nextLoading, setNextLoading] = useState(true);

    const gamesCache = useRef(
        new Map<string, { games: Game[]; version: string }>()
    );

    const makeDateKey = (start: string, end: string) =>
        `${league ?? sport ?? "all"}:${start}:${end}`;

    const [loading, setLoading] = useState(true);
    const hasLoadedOnce = useRef(false);
    const [error, setError] = useState<string | null>(null);
    const [now, setNow] = useState(() => Date.now());

    const [sortBy, setSortBy] = useState<
        "slop" 
        | "date" 
        | "watchability" 
        | "overall" 
        | "live" 
        | "watchable-slop"
    >("live");


    const dateRowTrackRef = useRef<HTMLDivElement>(null);
    const dateRowStepRef = useRef(0);

    const [showFilters, setShowFilters] = useState(false);

    const [visibleCount, setVisibleCount] = useState(12);
    const [ sortDirection, setSortDirection ] = useState("asc");

    const router = useRouter();
    const searchParams = useSearchParams();
    const routeParams = useParams<{ league: string }>();

    const category = routeParams.league?.toLowerCase() ?? null;

    const league = leagues.some((item) => item.id === category)
        ? category
        : null;

    const sport = league ? null : category;

    const gamesBaseUrl = category
        ? `/${category}/games`
        : "/games";

    // Cancel obsolete team refreshes when entering general games page
    useEffect(() => {
        if (category !== null) return;

        fetch(
            `${process.env.NEXT_PUBLIC_API_URL}/api/team-refresh/cancel`,
            {
                method: "POST",
                cache: "no-store",
                keepalive: true,
            }
        ).catch((error) => {
            console.error("Failed to cancel team refreshes:", error);
        });
    }, [category]);
        
    const displayName = leagues.find((item) => item.id === league)?.name || sport;

    const DEFAULT_LEAGUE_DAYS = 1;
    const DEFAULT_SPORT_DAYS = 1;
    const DEFAULT_ALL_DAYS = 1;

    const defaultDays = sport
        ? DEFAULT_SPORT_DAYS - 1
        : league
            ? DEFAULT_LEAGUE_DAYS - 1
            : DEFAULT_ALL_DAYS - 1;

    const start = searchParams.get("start");
    const end = searchParams.get("end");

    // Normalize date range
    let effectiveStart = start;
    let effectiveEnd = end;

    if (!effectiveStart && !effectiveEnd) {
        effectiveStart = formatDate(new Date());
    }

    else if (!effectiveStart && effectiveEnd) {
        effectiveStart = effectiveEnd;
    }

    if (!effectiveEnd) {
        const defaultEnd = new Date();

        defaultEnd.setDate(
            defaultEnd.getDate() + defaultDays
        );

        effectiveEnd = formatDate(defaultEnd);
    }

    if (
        effectiveStart &&
        effectiveEnd &&
        effectiveStart > effectiveEnd
    ) {
        [effectiveStart, effectiveEnd] = [
            effectiveEnd,
            effectiveStart,
        ];
    }

    const navigationDates = useRef({
        start: effectiveStart!,
        end: effectiveEnd!,
    });

    const getShiftedDateUrl = (days: number) => {
        const startDate = new Date(`${navigationDates.current.start}T00:00:00`);
        const endDate = new Date(`${navigationDates.current.end}T00:00:00`);

        startDate.setDate(startDate.getDate() + days);
        endDate.setDate(endDate.getDate() + days);

        const nextStart = formatDate(startDate);
        const nextEnd = formatDate(endDate);

        navigationDates.current = {
            start: nextStart,
            end: nextEnd,
        };

        const params = new URLSearchParams(window.location.search);

        const today = formatDate(new Date());

        if (nextStart === today && nextEnd === today) {
            params.delete("start");
            params.delete("end");
        } else {
            params.set("start", nextStart);
            params.set("end", nextEnd);
        }

        const query = params.toString();

        return `${window.location.pathname}${query ? `?${query}` : ""}`;
    };

    const swipeContainerRef = useRef<HTMLDivElement>(null);
    const previousPanelRef = useRef<HTMLDivElement>(null);
    const currentPanelRef = useRef<HTMLDivElement>(null);
    const nextPanelRef = useRef<HTMLDivElement>(null);

    const panelHeightsRef = useRef({
        previous: 0,
        current: 0,
        next: 0,
    });

    const swipeProgressRef = useRef(0);

    const updateSwipeHeight = useCallback(
        (progress: number, animate = false) => {
            swipeProgressRef.current = progress;

            // Synchronize date row with card drag
            if (dateRowTrackRef.current) {
                dateRowTrackRef.current.style.setProperty(
                    "--date-swipe-offset",
                    `${-progress * dateRowStepRef.current}px`
                );
            }

            const heights = panelHeightsRef.current;

            if (heights.current === 0) return;

            const targetHeight =
                progress > 0
                    ? heights.next
                    : heights.previous;

            const clampedProgress = Math.min(1, Math.abs(progress));

            const height =
                heights.current +
                (targetHeight - heights.current) * clampedProgress;

            const container = swipeContainerRef.current;

            if (!container || height <= 0) return;

            const nextHeight = `${height}px`;

            if (container.style.height !== nextHeight) {
                container.style.transition = animate
                    ? "height 250ms ease-out"
                    : "none";

                container.style.height = nextHeight;
            }
        },
        []
    );

    const {
        offset,
        dragging,
        direction,
        transitioning,
        transitionKey,
        resetting,
        finishTransition,
        completeTransition,
        navigate,
        ...swipeHandlers
    } = useSwipeNavigation({
        onSwipeLeft: () => {
            router.push(getShiftedDateUrl(1));
        },
        onSwipeRight: () => {
            router.push(getShiftedDateUrl(-1));
        },
        onSwipeProgress: updateSwipeHeight,
    });

    const [loadedDateKey, setLoadedDateKey] = useState<string | null>(null);

    const dateKey = makeDateKey(effectiveStart!, effectiveEnd!);

    useEffect(() => {
        navigationDates.current = {
            start: effectiveStart!,
            end: effectiveEnd!,
        };
    }, [dateKey]);

    const previousDateKey = useRef(dateKey);

    useLayoutEffect(() => {
        if (previousDateKey.current !== dateKey) {
            previousDateKey.current = dateKey;
            completeTransition();
        }
    }, [dateKey, completeTransition]);

    useLayoutEffect(() => {
        const panels = [
            previousPanelRef.current,
            currentPanelRef.current,
            nextPanelRef.current,
        ].filter((panel): panel is HTMLDivElement => panel !== null);

        const observer = new ResizeObserver(() => {
            updateSwipeHeight(swipeProgressRef.current);
        });

        panels.forEach((panel) => observer.observe(panel));

        // Set the initial container height.
        updateSwipeHeight(0);

        return () => observer.disconnect();
    }, [updateSwipeHeight]);

    const currentVersion = useRef<{
        key: string;
        version: string;
    } | null>(null);

    const shiftDateRange = (days: number) => {
        const startDate = new Date(`${effectiveStart}T00:00:00`);
        const endDate = new Date(`${effectiveEnd}T00:00:00`);

        startDate.setDate(startDate.getDate() + days);
        endDate.setDate(endDate.getDate() + days);

        return {
            start: formatDate(startDate),
            end: formatDate(endDate),
        };
    };

    const previousRange = shiftDateRange(-1);
    const nextRange = shiftDateRange(1);

    const previousKey = makeDateKey(
        previousRange.start,
        previousRange.end
    );

    const nextKey = makeDateKey(
        nextRange.start,
        nextRange.end
    );


    useEffect(() => {
        const controller = new AbortController();

        const loadAdjacentGames = async () => {
            const previousRange = shiftDateRange(-1);
            const nextRange = shiftDateRange(1);

            const previousKey = makeDateKey(
                previousRange.start,
                previousRange.end
            );

            const nextKey = makeDateKey(
                nextRange.start,
                nextRange.end
            );

            // Display cached games immediately
            const cachedPrevious = gamesCache.current.get(previousKey);
            const cachedNext = gamesCache.current.get(nextKey);

            if (cachedPrevious) {
                setPreviousGames(cachedPrevious.games);
                setPreviousGamesKey(previousKey);
                setPreviousLoading(false);
            } else {
                setPreviousGames([]);
                setPreviousGamesKey(null);
                setPreviousLoading(true);
            }

            if (cachedNext) {
                setNextGames(cachedNext.games);
                setNextGamesKey(nextKey);
                setNextLoading(false);
            } else {
                setNextGames([]);
                setNextGamesKey(null);
                setNextLoading(true);
            }

            try {
                const versionResponse = await fetch(
                    `${process.env.NEXT_PUBLIC_API_URL}/api/version`,
                    {
                        cache: "no-store",
                        signal: controller.signal,
                    }
                );

                if (!versionResponse.ok) {
                    throw new Error("Failed to get version");
                }

                const { version } = await versionResponse.json() as any;
                const versionString = String(version);

                const previousValid =
                    cachedPrevious?.version === versionString;

                const nextValid =
                    cachedNext?.version === versionString;

                // Only fetch if an adjacent range is missing or outdated
                if (previousValid && nextValid) return;

                const combinedStart = previousValid
                    ? nextRange.start
                    : previousRange.start;

                const combinedEnd = nextValid
                    ? previousRange.end
                    : nextRange.end;

                const params = new URLSearchParams();

                if (sport) {
                    params.set("sport", slugify(sport));
                } else if (league) {
                    params.set("league", league);
                }

                params.set("start", combinedStart);
                params.set("end", combinedEnd);
                params.set("version", versionString);

                const response = await fetch(
                    `${process.env.NEXT_PUBLIC_API_URL}/api/games?${params}`,
                    {
                        cache: "no-store",
                        signal: controller.signal,
                    }
                );

                if (!response.ok) {
                    throw new Error("Failed to fetch adjacent games");
                }

                const data: Game[] = await response.json();

                if (controller.signal.aborted) return;

                const filterRange = (
                    range: { start: string; end: string }
                ) => data.filter((game) => {
                    const localDate = formatDate(new Date(game.date));

                    return (
                        localDate >= range.start &&
                        localDate <= range.end
                    );
                });

                if (!previousValid) {
                    const previous = filterRange(previousRange);

                    gamesCache.current.set(previousKey, {
                        games: previous,
                        version: versionString,
                    });

                    setPreviousGames(previous);
                    setPreviousGamesKey(previousKey);
                }

                if (!nextValid) {
                    const next = filterRange(nextRange);

                    gamesCache.current.set(nextKey, {
                        games: next,
                        version: versionString,
                    });

                    setNextGames(next);
                    setNextGamesKey(nextKey);
                }

            } catch (error) {
                if (
                    error instanceof Error &&
                    error.name !== "AbortError"
                ) {
                    console.error(
                        "Failed to preload adjacent games:",
                        error
                    );
                }
            } finally {
                if (!controller.signal.aborted) {
                    setPreviousLoading(false);
                    setNextLoading(false);
                }
            }
        };

        loadAdjacentGames();

        return () => controller.abort();

    }, [dateKey, league, sport]);


    // Reset filters on reload
    useEffect(() => {
        setSortBy("live");
        setSortDirection("desc");
    }, [sport, league]);

    useEffect(() => {
        const controller = new AbortController();

        let initialLoad = true;

        const cached = gamesCache.current.get(dateKey);

        if (cached) {
            setGames(cached.games);
            setLoading(false);
            setLoadedDateKey(dateKey);

            currentVersion.current = {
                key: dateKey,
                version: cached.version,
            };
        } else {
            setLoading(true);
        }

        setVisibleCount(12);
        setError(null);

        const loadGames = async () => {
            try {
                // Get current hourly dataset version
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

                const { version } = await versionResponse.json() as any;
                const newVersion = String(version);

                if (
                    currentVersion.current?.key === dateKey &&
                    currentVersion.current.version === newVersion
                ) {
                    setLoading(false);
                    setLoadedDateKey(dateKey);
                    return;
                }

                const params = new URLSearchParams();

                if (sport) {
                    params.set("sport", slugify(sport));
                } else if (league) {
                    params.set("league", league);
                }

                if (effectiveStart) {
                    params.set("start", effectiveStart);
                }

                if (effectiveEnd) {
                    params.set("end", effectiveEnd);
                }

                params.set("version", newVersion);

                const response = await fetch(
                    `${process.env.NEXT_PUBLIC_API_URL}/api/games?${params}`,
                    {
                        cache: "no-store",
                        signal: controller.signal,
                    }
                );

                if (!response.ok) {
                    const data: { error?: string } = await response.json();

                    throw new Error(
                        data.error || "Failed to fetch games."
                    );
                }

                const data: Game[] = await response.json();

                if (controller.signal.aborted) return;

                const filteredGames = data.filter((game) => {
                    const gameDate = new Date(game.date);

                    const localGameDate =
                        `${gameDate.getFullYear()}-${String(
                            gameDate.getMonth() + 1
                        ).padStart(2, "0")}-${String(
                            gameDate.getDate()
                        ).padStart(2, "0")}`;

                    return (
                        (!effectiveStart || localGameDate >= effectiveStart) &&
                        (!effectiveEnd || localGameDate <= effectiveEnd)
                    );
                });

                gamesCache.current.set(dateKey, {
                    games: filteredGames,
                    version: newVersion,
                });

                // Display all games immediately
                currentVersion.current = {
                    key: dateKey,
                    version: newVersion,
                };

                setGames(filteredGames);
                setError(null);

                hasLoadedOnce.current = true;
                initialLoad = false;
                setLoading(false);
                setLoadedDateKey(dateKey);

                setError(null);

            } catch (err) {
                if (
                    err instanceof Error &&
                    err.name === "AbortError"
                ) {
                    return;
                }

                console.error("Failed to load games:", err);

                if (initialLoad) {
                    initialLoad = false;
                    setLoading(false);
                    setError(
                        err instanceof Error
                            ? err.message
                            : "Something went wrong."
                    );
                    setLoadedDateKey(dateKey);
                }
            }
        };

        // Initial load
        loadGames();

        // Check for new games every 30 seconds
        const interval = setInterval(
            loadGames,
            30 * 1000
        );

        return () => {
            controller.abort();
            clearInterval(interval);
        };
    }, [dateKey, league, sport, effectiveStart, effectiveEnd, retryKey]);


    const fetchLiveScores = async (
        liveGames: Game[],
        signal: AbortSignal
    ): Promise<(LiveScore & { league: string })[]> => {
        const scores: (LiveScore & { league: string })[] = [];
        let nextIndex = 0;

        const worker = async () => {
            while (nextIndex < liveGames.length) {
                if (signal.aborted) return;

                const index = nextIndex++;
                const game = liveGames[index];

                try {
                    const params = new URLSearchParams({
                        league: game.league,
                        date: game.date,
                    });

                    const url =
                        `${process.env.NEXT_PUBLIC_API_URL}/api/game/${game.game_id}/score?${params}`;

                    const response = await fetch(url, {
                        cache: "no-store",
                        signal,
                    });

                    if (!response.ok) {
                        throw new Error(`HTTP ${response.status}`);
                    }

                    const score: LiveScore = await response.json();

                    scores.push({
                        ...score,
                        league: game.league,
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
                { length: Math.min(4, liveGames.length) },
                () => worker()
            )
        );

        return scores;
    };


    const gamesRef = useRef<Game[]>([]);

    useEffect(() => {
        gamesRef.current = games;
    }, [games]);

    useEffect(() => {
        if (loading || games.length === 0) return;

        const controller = new AbortController();

        let updating = false;

        const updateLiveGames = async () => {
            if (updating) return;

            updating = true;

            try {
                const liveGames = gamesRef.current
                    .filter((game) => {
                        return (
                            game.actual_slop == null &&
                            new Date(game.date).getTime() <= Date.now()
                        );
                    })
                    .sort(
                        (a, b) =>
                            new Date(a.date).getTime() -
                            new Date(b.date).getTime()
                    );

                const scores = await fetchLiveScores(
                    liveGames,
                    controller.signal
                );

                if (controller.signal.aborted) return;


                setGames((currentGames) =>
                    currentGames.map((game) => {
                        const score = scores.find(
                            (item) =>
                                String(item.game_id) === String(game.game_id) &&
                                item.league === game.league
                        );

                        if (!score) return game;

                        return {
                            ...game,

                            // Scores
                            home_score: score.home_score ?? game.home_score,
                            away_score: score.away_score ?? game.away_score,

                            // Details
                            status: score.status ?? game.status,
                            game_phase: score.game_phase ?? game.game_phase,
                            phase_detail: score.phase_detail,
                            phase_remaining: score.phase_remaining,

                            // Metrics
                            actual_slop: score.actual_slop ?? game.actual_slop,
                            actual_watchability: score.actual_watchability ?? game.actual_watchability,
                            watchability_percentile: score.watchability_percentile ?? game.watchability_percentile,
                            slop_percentile: score.slop_percentile ?? game.slop_percentile,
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

        // Fetch scores immediately after games load
        updateLiveGames();

        // Refresh scores every minute
        const interval = setInterval(
            updateLiveGames,
            30 * 1000
        );

        return () => {
            controller.abort();
            clearInterval(interval);
        };
    }, [dateKey, games.length, loading]);

    useEffect(() => {
        if (loading || loadedDateKey !== dateKey) return;

        const cached = gamesCache.current.get(dateKey);

        if (!cached) return;

        gamesCache.current.set(dateKey, {
            ...cached,
            games,
        });
    }, [games, dateKey, loadedDateKey, loading]);

    useEffect(() => {
        const interval = setInterval(() => {
            setNow(Date.now());
        }, 1000);

        return () => clearInterval(interval);
    }, []);

    const sortGames = (items: Game[]) => {
        return [...items].sort((a, b) => {
            let comparison: number;

            if (sortBy === "live") {
                const aTime = new Date(a.date).getTime();
                const bTime = new Date(b.date).getTime();

                const aLive = aTime <= now && a.actual_slop == null;
                const bLive = bTime <= now && b.actual_slop == null;

                const aCompleted = a.actual_slop != null;
                const bCompleted = b.actual_slop != null;

                const aGroup = aLive ? 0 : aCompleted ? 2 : 1;
                const bGroup = bLive ? 0 : bCompleted ? 2 : 1;

                if (aGroup !== bGroup) {
                    return sortDirection === "desc"
                        ? aGroup - bGroup
                        : bGroup - aGroup;
                }

                if (aGroup === 1) {
                    return sortDirection === "desc"
                        ? aTime - bTime
                        : bTime - aTime;
                }

                comparison = aTime - bTime;

                return sortDirection === "desc"
                    ? -comparison
                    : comparison;
            }

            else if (sortBy === "slop") {
                comparison =
                    (a.slop_percentile ?? 0) -
                    (b.slop_percentile ?? 0);
            }

            else if (sortBy === "watchability") {
                comparison =
                    (a.watchability_percentile ?? 0) -
                    (b.watchability_percentile ?? 0);
            }

            else if (sortBy === "watchable-slop") {
                const split = 0.5;

                const aScore =
                    (a.watchability_percentile ?? 0) * split +
                    (a.slop_percentile ?? 0) * (1 - split);

                const bScore =
                    (b.watchability_percentile ?? 0) * split +
                    (b.slop_percentile ?? 0) * (1 - split);

                comparison = aScore - bScore;
            }

            else if (sortBy === "overall") {
                const aOverall =
                    1 - ((a.slop_percentile ?? 0) *
                    (1 - (a.watchability_percentile ?? 0)));

                const bOverall =
                    1 - ((b.slop_percentile ?? 0) *
                    (1 - (b.watchability_percentile ?? 0)));

                comparison = aOverall - bOverall;
            }

            else {
                comparison =
                    new Date(a.date).getTime() -
                    new Date(b.date).getTime();
            }

            return sortDirection === "asc"
                ? comparison
                : -comparison;
        });
    };

    const cachedCurrent = gamesCache.current.get(dateKey);

    const displayGames =
        loadedDateKey === dateKey
            ? games
            : cachedCurrent?.games ?? [];

    const displayLoading =
        loadedDateKey !== dateKey &&
        !cachedCurrent;

    const sortedGames = sortGames(displayGames);

    const loadMoreRef = useRef<HTMLDivElement>(null);

    useEffect(() => {
        const sentinel = loadMoreRef.current;

        if (!sentinel || visibleCount >= sortedGames.length) return;

        let timeout: NodeJS.Timeout;

        const observer = new IntersectionObserver(
            (entries) => {
                if (entries[0].isIntersecting) {
                    observer.unobserve(sentinel);

                    timeout = setTimeout(() => {
                        setVisibleCount((count) =>
                            Math.min(count + 12, sortedGames.length)
                        );
                    }, 150);
                }
            },
            {
                root: null,
                rootMargin: "0px",
                threshold: 0,
            }
        );

        observer.observe(sentinel);

        return () => {
            observer.disconnect();
            clearTimeout(timeout);
        };
    }, [visibleCount, sortedGames.length]);

    const currentContent = (
        <>
            {displayLoading ? (
                <GamesSkeleton showLeague={!!sport}/>
            ) : error && displayGames.length === 0 ? (
                <div className="
                    flex
                    flex-1
                    items-center
                    justify-center
                    px-6
                    py-12
                    text-white
                ">
                    <div className="
                        w-full
                        max-w-md
                        text-center
                    ">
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

                        <h2 className="
                            text-2xl
                            font-bold
                            tracking-tight
                        ">
                            Unable to Load Games
                        </h2>

                        <p className="
                            mt-3
                            text-sm
                            leading-relaxed
                            text-gray-400
                        ">
                            We couldn't load the games right now.
                            Please check your connection and try again.
                        </p>

                        <button
                            type="button"
                            onClick={() => {
                                setError(null);
                                setLoading(true);
                                setLoadedDateKey(null);
                                setRetryKey((current: number) => current + 1);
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
            ) : displayGames.length === 0 ? (
                <div className="mt-6 rounded-xl border border-zinc-800 bg-zinc-900 p-8 text-center">
                    <span className="text-lg font-semibold">
                        No games found
                    </span>

                    <p className="mt-2 text-sm">
                        There are no upcoming games for this league.
                    </p>

                    <Link
                        className="mt-2 inline-block"
                        href="/"
                    >
                        &lt; Return to Home
                    </Link>
                </div>
            ) : ( 
                
                <>
                    <div className="
                        mt-6
                        grid 
                        auto-rows-fr
                        grid-cols-1 
                        gap-4 
                        sm:grid-cols-2 
                        lg:grid-cols-3
                        xl:grid-cols-4
                    ">
                        {sortedGames.slice(0, visibleCount).map((game, index) => {

                            return (
                                <FeaturedGameCard
                                    key={game.game_id}
                                    game={game}
                                    now={now}
                                    className="game-fade-up"
                                    style={{
                                        animationDelay: `${(index % 12) * 50}ms`,
                                    }}
                                />
                            );
                        })}
                    </div>
                    {visibleCount < sortedGames.length && (
                        <div
                            ref={loadMoreRef}
                            className="h-10"
                            aria-hidden="true"
                        />
                    )}
                </>
            )}
        </>
    );

    const renderGames = (items: Game[]) => {
        const sorted = sortGames(items);

        if (sorted.length === 0) {
            return (
                <div className="mt-6 rounded-xl border border-zinc-800 bg-zinc-900 p-8 text-center">
                    <h2 className="text-lg font-semibold">
                        No games found
                    </h2>

                    <p className="mt-2 text-sm text-zinc-500">
                        There are no upcoming games for this league.
                    </p>

                    <Link
                        className="mt-2 inline-block"
                        href="/"
                    >
                        &lt; Return to Home
                    </Link>
                </div>
            );
        }

        return (
            <div className="
                mt-6
                grid
                auto-rows-fr
                grid-cols-1
                gap-4
                sm:grid-cols-2
                lg:grid-cols-3
                max-w-screen
            ">
                {sorted.slice(0, visibleCount).map((game, index) => (
                    <FeaturedGameCard
                        key={`${game.league}-${game.game_id}`}
                        game={game}
                        now={now}
                        className="game-fade-up"
                        style={{
                            animationDelay: `${(index % 12) * 50}ms`,
                        }}
                    />
                ))}
            </div>
        );
    };

    const [dateRowClickOffset, setDateRowClickOffset] = useState<number | null>(null);

    const pendingDateClick = useRef<string | null>(null);

    useLayoutEffect(() => {
        setDateRowClickOffset(null);
        pendingDateClick.current = null;

        dateRowTrackRef.current?.style.removeProperty(
            "--date-swipe-offset"
        );
    }, [dateKey]);

    useLayoutEffect(() => {
        const track = dateRowTrackRef.current;
        if (!track) return;

        const updateStep = () => {
            const tile = track.children[0] as HTMLElement | undefined;
            if (!tile) return;

            const gap = parseFloat(getComputedStyle(track).columnGap) || 0;

            dateRowStepRef.current =
                tile.getBoundingClientRect().width + gap;
        };

        updateStep();

        const observer = new ResizeObserver(updateStep);
        observer.observe(track);

        return () => observer.disconnect();
    }, []);

    useLayoutEffect(() => {
        const updateHeights = () => {
            panelHeightsRef.current = {
                previous: previousPanelRef.current?.offsetHeight ?? 0,
                current: currentPanelRef.current?.offsetHeight ?? 0,
                next: nextPanelRef.current?.offsetHeight ?? 0,
            };

            updateSwipeHeight(swipeProgressRef.current);
        };

        const panels = [
            previousPanelRef.current,
            currentPanelRef.current,
            nextPanelRef.current,
        ].filter((panel): panel is HTMLDivElement => panel !== null);

        const observer = new ResizeObserver(updateHeights);

        panels.forEach((panel) => observer.observe(panel));

        updateHeights();

        return () => observer.disconnect();
    }, [updateSwipeHeight]);

    const lastScrollY = useRef(0);
    useEffect(() => {
        const handleScroll = () => {
            const currentScrollY = window.scrollY;
            const scrollingDown = currentScrollY > lastScrollY.current;

            if (scrollingDown && currentScrollY > 50) {
                setShowFilters(false);
            }

            lastScrollY.current = currentScrollY;
        };

        window.addEventListener("scroll", handleScroll, { passive: true });

        return () => {
            window.removeEventListener("scroll", handleScroll);
        };
    }, []);

    const isDateRange = effectiveStart !== effectiveEnd;

    const rangeDates = [
        new Date(`${effectiveStart}T00:00:00`),
        new Date(`${effectiveEnd}T00:00:00`),
    ];

    return (
        <main className="
            w-full 
            min-w-0 
            max-w-full 
            overflow-x-hidden
            p-6 
            text-white
        ">
            <div className="
                flex
                flex-col
                gap-2
                w-full
                justify-center
            ">
                {/* HEADER */}
                <div className="flex items-start justify-between gap-4">

                    <h1 className="
                        flex
                        text-3xl
                        sm:text-4xl
                        font-bold
                        sm:w-auto
                        sm:text-left
                        ml-2
                    ">
                        {displayName
                            ? `Upcoming ${displayName.charAt(0).toUpperCase() + displayName.slice(1)} Games`
                            : "All Upcoming Games"
                        }
                    </h1>

                    <div className="flex items-center gap-2 mt-1.5">

                        {/* CALENDAR */}
                        <DayPickerClient
                            key={`${start ?? "default"}-${end ?? "default"}`}
                            initialMonth={
                                start ? new Date(`${start}T00:00:00`) : new Date()
                            }
                            initialRange={
                                start && end
                                    ? {
                                        from: new Date(`${start}T00:00:00`),
                                        to: new Date(`${end}T00:00:00`),
                                    }
                                    : {
                                        from: new Date(),
                                        to: new Date(
                                            new Date().setDate(
                                                new Date().getDate() + defaultDays
                                            )
                                        ),
                                    }
                            }
                            onChange={(range) => {
                                if (!range?.from || !range?.to) return;

                                const params = new URLSearchParams(searchParams.toString());
                                params.set("start", formatDate(range.from));
                                params.set("end", formatDate(range.to));

                                router.push(`${gamesBaseUrl}?${params.toString()}`);
                            }}
                        />

                        {/* FILTER TOGGLE */}
                        <button
                            type="button"
                            onClick={() => setShowFilters((current) => !current)}
                            aria-label="Toggle filters"
                            aria-expanded={showFilters}
                            className="
                                rounded-lg
                                border
                                border-zinc-700
                                bg-zinc-900
                                p-2
                                text-zinc-300
                                transition
                                hover:bg-zinc-800
                                hover:text-white
                            "
                        >
                            {showFilters
                                ? <X size={20} />
                                : <SlidersHorizontal size={20} />
                            }
                        </button>

                    </div>
                </div>

                {/* FILTERS DRAWER */}
                <div
                    className={`
                        grid
                        transition-[grid-template-rows,opacity]
                        duration-300
                        ease-in-out
                        ${showFilters
                            ? "grid-rows-[1fr] opacity-100"
                            : "grid-rows-[0fr] opacity-0"
                        }
                    `}
                    aria-hidden={!showFilters}
                >
                    <div className="overflow-hidden">
                        <div className="
                            flex
                            flex-col
                            gap-3
                            sm:flex-row
                            sm:justify-end
                        ">
                            <div className="relative w-full sm:w-auto">
                                <select
                                    value={sortBy}
                                    onChange={(e) => {
                                        const value = e.target.value as
                                            | "slop"
                                            | "date"
                                            | "watchability"
                                            | "watchable-slop"
                                            | "overall"
                                            | "live";

                                        setSortBy(value);
                                        setSortDirection(
                                            value === "slop" ||
                                            value === "watchability" ||
                                            value === "watchable-slop" ||
                                            value === "overall" ||
                                            value === "live"
                                                ? "desc"
                                                : "asc"
                                        );
                                    }}
                                    tabIndex={showFilters ? 0 : -1}
                                    className="
                                        w-full
                                        appearance-none
                                        rounded-lg
                                        border
                                        border-zinc-700
                                        bg-zinc-900
                                        px-3
                                        py-2
                                        pr-9
                                        text-sm
                                        text-zinc-200
                                        outline-none
                                        sm:w-auto
                                    "
                                >
                                    <option value="live">Live</option>
                                    <option value="date">Date</option>
                                    <option value="slop">Slop</option>
                                    <option value="watchability">Watchability</option>
                                    <option value="watchable-slop">Watchable Slop</option>
                                    <option value="overall">Overall</option>
                                </select>
                                <ChevronDown
                                    size={16}
                                    className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-zinc-400"
                                />
                            </div>

                            <button
                                type="button"
                                onClick={() =>
                                    setSortDirection((current) =>
                                        current === "asc" ? "desc" : "asc"
                                    )
                                }
                                tabIndex={showFilters ? 0 : -1}
                                aria-label={`Switch to ${sortDirection === "asc" ? "descending" : "ascending"} order`}
                                className="
                                    flex
                                    min-w-32
                                    items-center
                                    justify-between
                                    whitespace-nowrap
                                    rounded-lg
                                    border
                                    border-zinc-700
                                    bg-zinc-900
                                    px-3
                                    py-2
                                    text-sm
                                    text-zinc-200
                                    transition
                                    hover:bg-zinc-800
                                "
                            >
                                <span>
                                    {sortDirection === "asc" ? "Ascending" : "Descending"}
                                </span>

                                <ChevronDown
                                    size={16}
                                    className={`
                                        transition-transform
                                        duration-150
                                        ${sortDirection === "desc" ? "rotate-180" : "rotate-0"}
                                    `}
                                />
                            </button>
                        </div>
                    </div>
                </div>

                {/* DATE ROW */}
                <div
                    className="
                        relative
                        w-full
                        overflow-hidden
                        [--date-tile-width:calc((100vw-5rem)/3)]
                        sm:[--date-tile-width:calc((100vw-7rem)/5)]
                        lg:[--date-tile-width:calc((100vw-9rem)/7)]
                    "
                    style={{ touchAction: "auto" }}
                    {...swipeHandlers}
                >

                    {/* Previous arrow */}
                    <button
                        type="button"
                        onClick={() => {
                            navigate(
                                "right",
                                (swipeContainerRef.current?.clientWidth ?? 0) + 16
                            );
                        }}
                        disabled={transitioning || resetting}
                        aria-label="Previous day"
                        className="
                            absolute
                            left-0
                            top-0
                            bottom-0
                            z-10
                            flex
                            items-center
                            justify-start
                            w-12
                            sm:w-16
                            pl-2
                            sm:pl-4
                            bg-linear-to-r
                            from-zinc-950
                            via-zinc-950/70
                            to-transparent
                            text-zinc-400
                            transition-colors
                            hover:text-white
                            disabled:opacity-30
                        "
                    >
                        <ChevronLeft size={22} strokeWidth={1.8} />
                    </button>

                    <div
                        ref={dateRowTrackRef}
                        className="
                            relative
                            left-1/2
                            flex
                            w-max
                        "
                        style={{
                            transform: `translateX(calc(
                                -50%
                                ${isDateRange ? " + (var(--date-tile-width) / 2)" : ""}
                                ${
                                    dragging
                                        ? " + var(--date-swipe-offset, 0px)"
                                        : transitioning
                                            ? direction === "left"
                                                ? " - var(--date-tile-width)"
                                                : " + var(--date-tile-width)"
                                            : dateRowClickOffset !== null
                                                ? ` + ${dateRowClickOffset}px`
                                                : ""
                                }
                            ))`,
                            transition:
                                dragging || resetting
                                    ? "none"
                                    : transitioning || dateRowClickOffset !== null
                                        ? "transform 250ms ease-out"
                                        : "none",
                            willChange: "transform",
                        }}
                        onTransitionEnd={(e) => {
                            if (
                                e.target !== e.currentTarget ||
                                e.propertyName !== "transform" ||
                                pendingDateClick.current === null
                            ) {
                                return;
                            }

                            const targetDate = pendingDateClick.current;
                            pendingDateClick.current = null;

                            const params = new URLSearchParams(searchParams.toString());

                            const today = formatDate(new Date());

                            if (targetDate === today) {
                                params.delete("start");
                                params.delete("end");
                            } else {
                                params.set("start", targetDate);
                                params.set("end", targetDate);
                            }

                            const query = params.toString();

                            router.push(`${gamesBaseUrl}${query ? `?${query}` : ""}`);
                        }}
                    >
                    
                        {Array.from({ length: 31 }, (_, i) => {

                            const startDate = new Date(`${effectiveStart}T00:00:00`);
                            const endDate = new Date(`${effectiveEnd}T00:00:00`);

                            const date = new Date(startDate);

                            if (isDateRange) {
                                if (i <= 14) {
                                    date.setDate(startDate.getDate() + (i - 14));
                                } else {
                                    date.setTime(endDate.getTime());
                                    date.setDate(endDate.getDate() + (i - 15));
                                }
                            } else {
                                date.setDate(startDate.getDate() + (i - 15));
                            }

                            const isToday = formatDate(date) === formatDate(new Date());

                            return (
                                <button
                                    key={i}
                                    type="button"
                                    onClick={() => {
                                        if (
                                            transitioning ||
                                            resetting ||
                                            pendingDateClick.current !== null
                                        ) {
                                            return;
                                        }

                                        const targetDate = formatDate(date);

                                        if (targetDate === effectiveStart) return;

                                        const steps = isDateRange
                                            ? i - 14.5
                                            : i - 15;

                                        pendingDateClick.current = targetDate;

                                        setDateRowClickOffset(-(steps * dateRowStepRef.current));
                                    }}
                                    className={`
                                        relative
                                        flex
                                        w-(--date-tile-width)
                                        shrink-0
                                        flex-col
                                        items-center
                                        justify-center
                                        gap-1
                                        py-2
                                        text-center
                                        transition
                                        hover:bg-zinc-800
                                    `}
                                >

                                    <span className="text-xs font-medium uppercase tracking-wider text-zinc-400">
                                        {isToday
                                            ? "Today"
                                            : date.toLocaleDateString("en-US", { weekday: "short" })
                                        }
                                    </span>

                                    <span className={`text-3xl font-bold ${
                                        isToday ? "text-blue-400" : "text-white"
                                    }`}>
                                        {date.getDate()}
                                    </span>

                                    <span className="text-sm text-zinc-400">
                                        {date.toLocaleDateString("en-US", { month: "short", year: "numeric" })}
                                    </span>
                                </button>
                            );
                        })}
                    </div>

                    {/* Date selection indicator */}
                    <div
                        className="
                            pointer-events-none
                            absolute
                            bottom-0
                            left-1/2
                            z-10
                            h-0.5
                            -translate-x-1/2
                            rounded-full
                            bg-blue-400/60
                        "
                        style={{
                            width: isDateRange
                                ? "calc(var(--date-tile-width) * 2)"
                                : "calc(var(--date-tile-width) / 2)",
                        }}
                    />

                    {/* Next arrow */}
                    <button
                        type="button"
                        onClick={() => {
                            navigate(
                                "left",
                                (swipeContainerRef.current?.clientWidth ?? 0) + 16
                            );
                        }}
                        disabled={transitioning || resetting}
                        aria-label="Next day"
                        className="
                            absolute
                            right-0
                            top-0
                            bottom-0
                            z-10
                            flex
                            items-center
                            justify-end
                            w-12
                            sm:w-16
                            pr-2
                            sm:pr-4
                            bg-linear-to-l
                            from-zinc-950
                            via-zinc-950/70
                            to-transparent
                            text-zinc-400
                            transition-colors
                            hover:text-white
                            disabled:opacity-30
                        "
                    >
                        <ChevronRight size={22} strokeWidth={1.8} />
                    </button>
                </div>

            </div>
            
            <div
                ref={swipeContainerRef}
                className="relative"
                style={{ touchAction: "auto" }}
                {...swipeHandlers}
            >
                <div
                    className="relative overflow-hidden"
                    style={{ height: "100%" }}
                >
                    <div
                        data-swipe-track
                        className="absolute inset-0"
                        style={{
                            width: "calc(300% + 2rem)",
                            transform: `translate3d(calc(-33.333333% - 0.333333rem + var(--swipe-offset, ${offset}px)), 0, 0)`,
                            transition: dragging || resetting
                                ? "none"
                                : "transform 250ms ease-out",
                            willChange: "transform",
                        }}
                        onTransitionEnd={(e) => {
                            if (
                                e.target === e.currentTarget &&
                                e.propertyName === "transform" &&
                                transitioning
                            ) {
                                finishTransition();
                            }
                        }}
                    >
                        {/* Previous date */}
                        <div
                            ref={previousPanelRef}
                            className="absolute left-0 top-0 min-w-0 pointer-events-none flow-root"
                            style={{
                                width: "calc((100% - 2rem) / 3)",
                            }}
                        >
                            {previousGamesKey !== previousKey || previousLoading
                                ? gamesCache.current.has(previousKey)
                                    ? renderGames(gamesCache.current.get(previousKey)!.games)
                                    : <GamesSkeleton showLeague={!!sport} />
                                : renderGames(previousGames)}
                        </div>

                        {/* Current date */}
                        <div
                            ref={currentPanelRef}
                            className="absolute top-0 min-w-0 flow-root"
                            style={{
                                left: "calc((100% - 2rem) / 3 + 1rem)",
                                width: "calc((100% - 2rem) / 3)",
                            }}
                        >
                            {currentContent}
                        </div>

                        {/* Next date */}
                        <div
                            ref={nextPanelRef}
                            className="absolute top-0 min-w-0 pointer-events-none flow-root"
                            style={{
                                left: "calc(2 * ((100% - 2rem) / 3 + 1rem))",
                                width: "calc((100% - 2rem) / 3)",
                            }}
                        >
                            {nextGamesKey !== nextKey || nextLoading
                                ? gamesCache.current.has(nextKey)
                                    ? renderGames(gamesCache.current.get(nextKey)!.games)
                                    : <GamesSkeleton showLeague={!!sport} />
                                : renderGames(nextGames)}
                        </div>
                    </div>
                </div>
            </div>

        </main>

    );
}

export default function Games() {
    return (
        <Suspense
            fallback={
                <main className="p-6 text-white">
                    <div className="text-zinc-400">
                        Loading games...
                    </div>
                </main>
            }
        >
            <GamesContent />
        </Suspense>
    );
}