"use client";

import AddToCalendar from "@/components/AddToCalendar";
import AutoFitText from "@/components/AutoFitText";
import Badge from "@/components/Badge";
import { useNotifications } from "@/components/NotificationProvider";
import PreviewSkeleton from "@/components/PreviewSkeleton";
import TeamLogo from "@/components/TeamLogo";
import { formatRecord } from "@/lib/formatRecord";
import { getHeatColour } from "@/lib/getHeatColour";
import { getLocalDate } from "@/lib/getLocalDate";
import { getSlopBadge } from "@/lib/getSlopBadge";
import { getStatusBadge } from "@/lib/getStatusBadgeLabel";
import { leagues } from "@/lib/leagues";
import { slugify } from "@/lib/slugify";
import { Game, GAME_PHASES, GAME_STATUSES, LiveScore } from "@/lib/types";
import { AlertCircle, ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { use, useEffect, useRef, useState } from "react";

type Props = {
    params: Promise<{
        league: string;
        id: string;
    }>;
};

export default function PreviewPage({ params }: Props) {

    const { notify, dismiss, dismissAll } = useNotifications();

    const { league, id } = use(params);
    const searchParams = useSearchParams();
    const date = searchParams.get("date");
    const ref = searchParams.get("ref");

    const [start, end] = ref?.split("_") ?? [];

    const [game, setGame] = useState<Game | null>(null);
    const gameRef = useRef<Game | null>(null);
    const hasFetchedScore = useRef(false);
    const versionRef = useRef<string | null>(null);

    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    const [now, setNow] = useState(() => Date.now());
    const nowRef = useRef(Date.now());

    useEffect(() => {
        const interval = setInterval(() => {
            nowRef.current = Date.now();
            setNow(nowRef.current);
        }, 1000);

        return () => clearInterval(interval);
    }, []);

    useEffect(() => {
        const controller = new AbortController();

        const fetchPreview = async () => {
            try {
                setLoading(true);
                gameRef.current = null;
                setGame(null);
                setError(null);
                hasFetchedScore.current = false;

                if (!date) {
                    throw new Error("Missing game date");
                }

                // Get the latest data version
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

                versionRef.current = String(version);

                const params = new URLSearchParams({
                    league,
                    date,
                    version: String(version),
                });

                const response = await fetch(
                    `${process.env.NEXT_PUBLIC_API_URL}/api/game/${id}?${params}`,
                    {
                        cache: "no-store",
                        signal: controller.signal,
                    }
                );

                if (!response.ok) {
                    throw new Error(`Games API failed: ${response.status}`);
                }
                
                const gameData: Game = await response.json();

                if (controller.signal.aborted) return;

                // Render game without waiting for live score
                gameRef.current = gameData;
                setGame(gameData);

            } catch (error) {
                if (
                    error instanceof Error &&
                    error.name === "AbortError"
                ) {
                    return;
                }

                console.error(error);

                setError(
                    error instanceof Error
                        ? error.message
                        : "Failed to load game preview"
                );
            } finally {
                if (!controller.signal.aborted) {
                    setLoading(false);
                }
            }
        };

        fetchPreview();

        return () => controller.abort();
    }, [id, league, date]);

    useEffect(() => {
        const controller = new AbortController();
        let updating = false;

        const refreshPreview = async () => {
            const currentGame = gameRef.current;

            if (
                !currentGame ||
                currentGame.actual_slop != null ||
                updating
            ) {
                return;
            }

            updating = true;

            try {
                const params = new URLSearchParams({
                    league,
                    date: currentGame.date,
                    ...(versionRef.current
                        ? { version: versionRef.current }
                        : {}),
                });

                const response = await fetch(
                    `${process.env.NEXT_PUBLIC_API_URL}/api/game/${id}?${params.toString()}`,
                    {
                        cache: "no-store",
                        signal: controller.signal,
                    }
                );

                if (!response.ok) {
                    throw new Error(
                        `Preview refresh failed: ${response.status}`
                    );
                }

                const updatedGame: Game = await response.json();

                if (!controller.signal.aborted) {
                    gameRef.current = updatedGame;
                    setGame(updatedGame);
                }

            } catch (error) {
                if (
                    error instanceof Error &&
                    error.name !== "AbortError"
                ) {
                    console.error(
                        "Failed to refresh game preview:",
                        error
                    );
                }
            } finally {
                updating = false;
            }
        };

        // Refresh immediately after the initial game has loaded.
        refreshPreview();

        // Continue refreshing every 60 seconds.
        const interval = setInterval(
            refreshPreview,
            60 * 1000
        );

        return () => {
            controller.abort();
            clearInterval(interval);
        };
    }, [id, league, game !== null]);

    useEffect(() => {
        const controller = new AbortController();
        let updating = false;

        const updateScore = async () => {
            const currentGame = gameRef.current;

            if (
                !currentGame ||
                currentGame.actual_slop != null ||
                new Date(currentGame.date).getTime() > nowRef.current ||
                updating
            ) {
                return;
            }

            updating = true;

            const notificationId = !hasFetchedScore.current
                ? notify("Fetching live score...", "info", null)
                : null;

            hasFetchedScore.current = true;

            try {
                const response = await fetch(
                    `${process.env.NEXT_PUBLIC_API_URL}/api/game/${id}/score?league=${encodeURIComponent(league)}&date=${encodeURIComponent(currentGame.date)}`,
                    {
                        cache: "no-store",
                        signal: controller.signal,
                    }
                );

                if (!response.ok) {
                    throw new Error(`Score request failed: ${response.status}`);
                }

                const score: LiveScore = await response.json();

                if (!controller.signal.aborted) {
                    const latestGame = gameRef.current;

                    if (!latestGame) return;


                    const updatedGame: Game = {
                        ...latestGame,

                        // Scores
                        home_score: score.home_score ?? latestGame.home_score,
                        away_score: score.away_score ?? latestGame.away_score,

                        // Details
                        status: score.status ?? latestGame.status,
                        game_phase: score.game_phase ?? latestGame.game_phase,
                        phase_detail: score.phase_detail,
                        phase_remaining: score.phase_remaining,

                        // Metrics
                        actual_slop: score.actual_slop ?? latestGame.actual_slop,
                        actual_watchability:
                            score.actual_watchability ?? latestGame.actual_watchability,
                        watchability_percentile:
                            score.watchability_percentile ?? latestGame.watchability_percentile,
                        slop_percentile:
                            score.slop_percentile ?? latestGame.slop_percentile,
                    };

                    gameRef.current = updatedGame;
                    setGame(updatedGame);

                    if (notificationId !== null) {
                        dismiss(notificationId);
                        notify("Live score updated successfully.", "success");
                    }
                }
            } catch (error) {
                if (
                    error instanceof Error &&
                    error.name !== "AbortError"
                ) {
                    console.error(`Failed to fetch score for ${id}:`, error);
                    notify("Failed to fetch live score.", "error");
                }
            } finally {
                updating = false;
            }
        };

        // Fetch immediately then refresh every minute
        updateScore();

        const interval = setInterval(
            updateScore,
            30 * 1000
        );

        return () => {
            controller.abort();
            clearInterval(interval);
        };
    }, [id, league, game !== null]);

    if (loading) {
        return (
            <main className="p-6 text-white">

                <div className="mx-auto max-w-5xl">

                    <PreviewSkeleton />
                </div>
            </main>
        );
    }

    if (error || !game) {
        return (
            <main className="
                flex 
                flex-1
                items-center 
                justify-center 
                px-6 py-12 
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

                    <h1 className="
                        text-2xl 
                        font-bold 
                        tracking-tight
                    ">
                        Unable to Load Game
                    </h1>

                    <p className="
                        mt-3 
                        text-sm 
                        leading-relaxed 
                        text-gray-400
                    ">
                        {error ?? "We couldn't load this game preview. It may be unavailable or no longer exist."}
                    </p>

                    <Link
                        href={`/${league}/games${start ? `?start=${start}` : ""}${end ? `&end=${end}` : ""}`}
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
                            hover:text-black!
                        "
                    >
                        <ArrowLeft className="h-4 w-4" />
                        Back to Games
                    </Link>
                </div>
            </main>
        );
    }

    const slop = game.slop_percentile;
    const watchability = game.watchability_percentile;

    const hasPercentiles =
        slop !== null &&
        watchability !== null &&
        Number.isFinite(slop) &&
        Number.isFinite(watchability);

    const badge = hasPercentiles
        ? getSlopBadge(slop, watchability)
        : null;

    const slopColour = slop !== null
        ? getHeatColour(slop)
        : undefined;

    const watchabilityColour = watchability !== null
        ? getHeatColour(1 - watchability)
        : undefined;

    const isFinal =
        game.status === GAME_STATUSES.FINAL ||
        game.actual_slop != null;

    const isLive =
        !isFinal &&
        new Date(game.date).getTime() <= now;

    const statusBadge = getStatusBadge(game, now);

    const showScores =
        isFinal ||
        (isLive &&
            game.home_score !== null &&
            game.away_score !== null);

    return (
        <main className="w-full p-6 text-white">
            <div className="mx-auto max-w-5xl">

                {/* HEADER */}
                <div className="
                    flex
                    flex-col
                    items-center
                    justify-center
                    text-center
                ">

                    <Link
                        href={`/${league}`}
                        className="
                            link
                            mb-1 
                            block
                            w-fit 
                            font-medium 
                            text-zinc-400 
                        "
                    >
                        {leagues.find((item) => item.id === league)?.name ?? league}
                    </Link>

                    <div className="mt-2 text-sm text-zinc-400">
                        {new Date(game.date).toLocaleString([], {
                            weekday: "long",
                            month: "long",
                            day: "numeric",
                            year: "numeric",
                            hour: "numeric",
                            minute: "2-digit",
                        })}
                    </div>
                    
                    <div className="
                        flex
                        flex-col
                        w-full
                        justify-center
                        items-center
                        mt-6 
                    ">

                        {(game.season_type === 1 || game.season_type === 3) && (
                            <div className="text-xs text-zinc-500 tracking-wide">
                                {game.season_type === 1 ? "PRESEASON" : "PLAYOFFS"}
                            </div>
                        )}

                        <div className="
                            mx-auto 
                            flex 
                            w-full 
                            max-w-3xl 
                            flex-wrap
                            items-stretch
                            justify-between 
                            gap-4 
                            sm:gap-8
                            sm:flex-nowrap
                        ">

                            {/* HOME */}
                            <div className="
                                flex
                                flex-col
                                w-0
                                flex-1
                                text-center
                            ">
                                <div className="text-zinc-500">
                                    HOME
                                </div>
                                <Link
                                    href={`/${league}/teams/${slugify(game.home_name)}?id=${game.home_id}`}
                                    target="_blank"
                                    className="
                                        flex
                                        flex-col
                                        flex-1
                                        w-full
                                        justify-center
                                        items-center
                                        wrap-break-words 
                                        text-[clamp(1.25rem,4vw,2.25rem)]
                                        font-bold 
                                        hover:underline 
                                    "
                                >
                                    <div className="
                                        flex
                                        flex-1
                                        items-center
                                        justify-center
                                        max-w-full
                                        min-w-0
                                        my-2
                                        sm:my-0
                                    ">
                                    
                                        <span className="
                                            block
                                            w-full 
                                            min-w-0
                                            whitespace-normal
                                            truncate
                                        ">
                                            {game.home_full_name}
                                        </span>                                        
                                    </div>

                                    <TeamLogo
                                        league={game.league}
                                        teamId={game.home_id}
                                        teamName={game.home_name}
                                    />
                                </Link>
                            </div>

                            {/* VS / DESKTOP SCORE */}
                            <div className="
                                flex
                                shrink-0
                                flex-col
                                items-center
                                justify-center
                                text-center
                            ">
                                <div className="
                                    text-lg
                                    font-semibold
                                    text-zinc-500
                                    sm:hidden
                                    px-1
                                ">
                                    VS
                                </div>

                                <div className="hidden sm:block space-y-2">
                                    {showScores ? (
                                        <>
                                            {statusBadge}
                                            <div className="
                                                flex
                                                flex-col
                                                items-center
                                                gap-2
                                                text-4xl 
                                                font-bold 
                                                text-white
                                            ">

                                                {game.home_score} - {game.away_score}
                                            </div>
                                        </>
                                    ) : (
                                        <div className="text-lg font-semibold text-zinc-500">
                                            VS
                                        </div>
                                    )}
                                </div>
                            </div>

                            {/* AWAY */}
                            <div className="
                                flex
                                flex-col
                                w-0
                                flex-1
                                text-center
                            ">
                                <div className="text-zinc-500">
                                    AWAY
                                </div>
                                <Link
                                    href={`/${league}/teams/${slugify(game.away_name)}?id=${game.away_id}`}
                                    target="_blank"
                                    className="
                                        flex
                                        flex-col
                                        flex-1
                                        w-full
                                        justify-center
                                        items-center
                                        wrap-break-words 
                                        text-[clamp(1.25rem,4vw,2.25rem)]
                                        font-bold 
                                        hover:underline 
                                    "
                                >
                                    <div className="
                                        flex
                                        flex-1
                                        items-center
                                        justify-center
                                        max-w-full
                                        min-w-0
                                        my-2
                                        sm:my-0
                                    ">
                                    
                                        <span className="
                                            block
                                            w-full 
                                            min-w-0
                                            whitespace-normal
                                            truncate
                                        ">
                                            {game.away_full_name}
                                        </span>                                        
                                    </div>
                                    
                                    <TeamLogo
                                        league={game.league}
                                        teamId={game.away_id}
                                        teamName={game.away_name}
                                    />
                                </Link>
                            </div>

                        </div>                        
                    </div>



                    {/* MOBILE SCORE */}
                    {showScores && (
                        <div className="
                            mt-4
                            text-center
                            flex
                            flex-col
                            items-center
                            sm:hidden
                            w-full
                            gap-4
                        ">
                            {(isLive || isFinal) && statusBadge}
                                
                            <div className="
                                flex
                                flex-row
                                w-full
                                items-center
                                justify-center
                                text-4xl 
                                font-bold 
                                text-white
                                gap-8
                            ">
                                <div className="w-0 flex-1 text-center">
                                    {game.home_score}
                                </div>
                                <div>-</div>
                                <div className="w-0 flex-1 text-center">
                                    {game.away_score}
                                </div>   
                            </div>

                        </div>
                    )}

                    <div className="mt-4 text-sm text-zinc-500">
                        {game.venue_full_name}
                    </div>

                    {badge && (
                        <div className="mt-5">
                            <Badge
                                title={badge.title}
                                x={2}
                                y={0.75}
                                colour={badge.colour}
                                className="rounded-md"
                            />
                        </div>
                    )}

                    {new Date(game.date).getTime() > now && (
                        <div className="mt-4 w-full max-w-xs">
                            <AddToCalendar game={game} />
                        </div>
                    )}
                </div>

                {/* PREDICTION */}
                <section className="mt-8">
                    <h2 className="mb-4 text-xl font-semibold">
                        Game {game.actual_slop === null ? "Prediction" : "Result"}
                    </h2>

                    <div className="grid grid-cols-2 gap-4">

                        <div className="rounded-xl border border-zinc-800 bg-zinc-900 p-6 text-center">
                            <div className="text-xs text-zinc-500">
                                SLOP
                            </div>

                            <div
                                className="mt-2 text-3xl font-bold"
                                style={{ color: slopColour }}
                            >
                                {slop !== null
                                    ? `${(slop * 100).toFixed(1)}%`
                                    : "—"}
                            </div>
                        </div>

                        <div className="rounded-xl border border-zinc-800 bg-zinc-900 p-6 text-center">
                            <div className="text-xs text-zinc-500">
                                WATCHABILITY
                            </div>

                            <div
                                className="mt-2 text-3xl font-bold"
                                style={{ color: watchabilityColour }}
                            >
                                {watchability !== null
                                    ? `${(watchability * 100).toFixed(1)}%`
                                    : "—"}
                            </div>
                        </div>

                    </div>
                </section>

                {/* TEAM COMPARISON */}
                <section className="mt-8">
                    <h2 className="mb-4 text-xl font-semibold">
                        Pre-Game Comparison
                    </h2>

                    <div className="overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900">

                        {/* HEADER */}
                        <div className="grid grid-cols-3 border-b border-zinc-800 p-5 text-center">

                            <Link
                                href={`/${league}/teams/${slugify(game.home_name)}?id=${game.home_id}`}
                                target="_blank"
                                className="
                                    link
                                    font-semibold 
                                    flex
                                    flex-col
                                    sm:flex-row
                                    items-center 
                                    justify-start
                                    gap-2
                                "
                            >
                                <TeamLogo
                                    league={game.league}
                                    teamId={game.home_id}
                                    teamName={game.home_full_name}
                                    className="h-5 w-5 flex-1 sm:flex-none"
                                />

                                <div className="font-semibold">
                                    {game.home_full_name}
                                </div>
                            </Link>
                            

                            <div className="my-auto text-xs text-zinc-500">
                                TEAM
                            </div>

                            <Link
                                href={`/${league}/teams/${slugify(game.away_name)}?id=${game.away_id}`}
                                target="_blank"
                                className="
                                    link
                                    font-semibold 
                                    flex
                                    flex-col
                                    sm:flex-row
                                    items-center 
                                    justify-end
                                    gap-2
                                "
                            >
                                <TeamLogo
                                    league={game.league}
                                    teamId={game.away_id}
                                    teamName={game.away_full_name}
                                    className="h-5 w-5 flex-1 sm:flex-none"
                                />

                                <div className="font-semibold">
                                    {game.away_full_name}
                                </div>
                            </Link>
                        </div>

                        {/* STANDING */}
                        <div className="grid grid-cols-3 items-center border-b border-zinc-800 p-5">
                                <div className="text-left font-semibold">
                                    #{game.home_standings ?? "-"}
                                </div>

                            <div className="text-center text-xs text-zinc-500">
                                STANDING
                            </div>

                                <div className="text-right font-semibold">
                                    #{game.away_standings ?? "-"}
                                </div>
                        </div>

                        {/* TEAM POINTS */}
                        {game.standings_type === "points" && (
                            <div className="grid grid-cols-3 items-center border-b border-zinc-800 p-5">
                                <div className="text-left font-semibold">
                                    {game.home_season_points ?? "-"}
                                </div>

                                <div className="text-center text-xs text-zinc-500">
                                    POINTS
                                </div>

                                <div className="text-right font-semibold">
                                    {game.away_season_points ?? "-"}
                                </div>
                            </div>
                        )}

                        {/* RECORD */}
                        <div className="grid grid-cols-3 items-center border-b border-zinc-800 p-5">
                            <AutoFitText 
                                maxFontSize={16}
                                minFontSize={0}
                                className="flex justify-start"
                            >
                                <span className="flex flex-row w-fit">
                                    {formatRecord(game, "home")}
                                </span>
                            </AutoFitText>

                            <div className="text-center text-xs text-zinc-500">
                                RECORD
                            </div>

                            <AutoFitText 
                                maxFontSize={16}
                                minFontSize={0}
                                className="flex justify-end"
                            >
                                <span className="flex flex-row w-fit">
                                    {formatRecord(game, "away")}
                                </span>
                            </AutoFitText>
                        </div>

                        {/* WIN % */}
                        <div className="grid grid-cols-3 items-center border-b border-zinc-800 p-5">
                            <div className="text-left font-semibold">
                                {(game.home_season_win_pct * 100).toFixed(1)}%
                            </div>

                            <div className="text-center text-xs text-zinc-500">
                                WIN %
                            </div>

                            <div className="text-right font-semibold">
                                {(game.away_season_win_pct * 100).toFixed(1)}%
                            </div>
                        </div>

                        {/* POINT DIFF */}
                        <div className="grid grid-cols-3 items-center border-b border-zinc-800 p-5">
                            <div className="text-left font-semibold">
                                {(game.home_season_point_diff ?? 0) >= 0
                                    ? `+${game.home_season_point_diff ?? 0}`
                                    : game.home_season_point_diff ?? 0}
                            </div>

                            <div className="text-center text-xs text-zinc-500">
                                POINT DIFF
                            </div>

                            <div className="text-right font-semibold">
                                {(game.away_season_point_diff ?? 0) >= 0
                                    ? `+${game.away_season_point_diff ?? 0}`
                                    : game.away_season_point_diff ?? 0}
                            </div>
                        </div>

                        {/* BADNESS */}
                        <div className="grid grid-cols-3 items-center p-5">
                            <div className="text-left font-semibold">
                                {(game.home_badness * 100).toFixed(1)}%
                            </div>

                            <div className="text-center text-xs text-zinc-500">
                                BADNESS
                            </div>

                            <div className="text-right font-semibold">
                                {(game.away_badness * 100).toFixed(1)}%
                            </div>
                        </div>

                    </div>
                </section>

                {/* RECENT GAMES */}
                <section className="mt-8">
                    <h2 className="mb-4 text-xl font-semibold">
                        Last 5 Games
                    </h2>

                    <div className="
                        flex
                        flex-col
                        sm:flex-row
                        gap-4
                    ">

                        {/* HOME RECENT */}
                        <div className="
                            rounded-xl 
                            border 
                            border-zinc-800 
                            bg-zinc-900 
                            p-5
                            pb-3
                            w-full
                            min-w-0
                        ">

                            <Link
                                href={`/${league}/teams/${slugify(game.home_name)}?id=${game.home_id}`}
                                target="_blank"
                                className="flex items-center gap-2 link w-fit"
                            >
                                <TeamLogo
                                    league={game.league}
                                    teamId={game.home_id}
                                    teamName={game.home_full_name}
                                    className="h-5 w-5"
                                />

                                <h3 className="font-semibold">
                                    {game.home_full_name}
                                </h3>
                            </Link>

                            <div className="mt-4">
                                {!!game.home_recent_games && game.home_recent_games.length === 0 ? (
                                    <div className="py-4 text-sm text-zinc-500">
                                        No recent games.
                                    </div>
                                ) : (
                                    game.home_recent_games?.slice(0, 5).map((recent_game) => {
                                        const isHome =
                                            recent_game.home_full_name === game.home_full_name;

                                        const teamScore = isHome
                                            ? recent_game.home_score
                                            : recent_game.away_score;

                                        const opponentScore = isHome
                                            ? recent_game.away_score
                                            : recent_game.home_score;

                                        const opponent = isHome
                                            ? recent_game.away_name
                                            : recent_game.home_name;

                                        if (teamScore === null || opponentScore === null) {
                                            return null;
                                        }

                                        const won = teamScore > opponentScore;
                                        const tie = teamScore === opponentScore;

                                        const statusBadgeClassName = `
                                            bg-transparent
                                            border-none
                                            px-0!
                                        `;
                                        const statusBadge = getStatusBadge(recent_game, now, statusBadgeClassName);

                                        return (
                                            <Link
                                                key={recent_game.game_id}
                                                href={`/${league}/preview/${recent_game.game_id}?date=${getLocalDate(recent_game.date)}`}
                                                target="_blank"
                                                className="
                                                    flex
                                                    items-center
                                                    justify-between
                                                    gap-2
                                                    border-t
                                                    border-zinc-800
                                                    px-3
                                                    py-2
                                                    transition
                                                    duration-150
                                                    hover:bg-zinc-800/50
                                                    active:scale-[0.99]
                                                    active:bg-zinc-800
                                                "
                                            >
                                                <div className="flex flex-col gap-1 items-start">
                                                    {(game.season_type === 1 || game.season_type === 3) && (
                                                        <div className="text-xs mb-2 text-zinc-500 tracking-wide">
                                                            {game.season_type === 1 ? "PRESEASON" : "PLAYOFFS"}
                                                        </div>
                                                    )}

                                                    <div className="text-xs text-zinc-500">
                                                        {new Date(recent_game.date).toLocaleDateString([], {
                                                            weekday: "short",
                                                            month: "short",
                                                            day: "numeric",
                                                            year: "numeric",
                                                        })}
                                                    </div>

                                                    <div className="
                                                        text-sm 
                                                        flex 
                                                        flex-col 
                                                        sm:flex-row-reverse 
                                                        justify
                                                        sm:gap-2
                                                    ">
                                                        {statusBadge}
                                                        <div className="flex flex-row gap-2">
                                                            <span
                                                                className={
                                                                    won
                                                                        ? "text-green-400"
                                                                        : tie
                                                                            ? "text-yellow-400"
                                                                            : "text-red-400"
                                                                }
                                                            >
                                                                {won ? "W" : tie ? "T" : "L"}
                                                            </span>
                                                            <span className="text-nowrap">
                                                                {teamScore} - {opponentScore}
                                                            </span>                                                            
                                                        </div>

                                                        
                                                    </div>

                                                    <div className="text-xs text-zinc-500">
                                                        {isHome ? "vs " : "@ "}{opponent}
                                                    </div>
                                                </div>

                                                <div className="
                                                    flex 
                                                    gap-2
                                                    md:gap-4 
                                                    text-sm 
                                                    font-semibold
                                                    flex-col
                                                    md:flex-row
                                                ">
                                                    <div
                                                        className="text-center"
                                                        style={{
                                                            color: recent_game.slop_percentile !== null
                                                                ? getHeatColour(recent_game.slop_percentile)
                                                                : undefined,
                                                        }}
                                                    >
                                                        <div className="text-[10px] text-zinc-500">
                                                            SLOP
                                                        </div>
                                                        {recent_game.slop_percentile !== null
                                                            ? `${(recent_game.slop_percentile * 100).toFixed(0)}%`
                                                            : "—"}
                                                    </div>

                                                    <div
                                                        className="text-center"
                                                        style={{
                                                            color: recent_game.watchability_percentile !== null
                                                                ? getHeatColour(1 - recent_game.watchability_percentile)
                                                                : undefined,
                                                        }}
                                                    >
                                                        <div className="text-[10px] text-zinc-500">
                                                            WATCHABILITY
                                                        </div>
                                                        {recent_game.watchability_percentile !== null
                                                            ? `${(recent_game.watchability_percentile * 100).toFixed(0)}%`
                                                            : "—"}
                                                    </div>
                                                </div>
                                            </Link>
                                        );
                                    })
                                )}
                            </div>
                        </div>

                        {/* AWAY RECENT */}
                        <div className="
                            rounded-xl 
                            border 
                            border-zinc-800 
                            bg-zinc-900 
                            p-5
                            pb-3
                            w-full
                            min-w-0
                        ">
                            <Link
                                href={`/${league}/teams/${slugify(game.away_name)}?id=${game.away_id}`}
                                target="_blank"
                                className="flex items-center gap-2 link w-fit"
                            >
                                <TeamLogo
                                    league={game.league}
                                    teamId={game.away_id}
                                    teamName={game.away_full_name}
                                    className="h-5 w-5"
                                />

                                <h3 className="font-semibold">
                                    {game.away_full_name}
                                </h3>
                            </Link>

                            <div className="mt-4">
                                {!!game.away_recent_games && game.away_recent_games.length === 0 ? (
                                    <div className="py-4 text-sm text-zinc-500">
                                        No recent games.
                                    </div>
                                ) : (
                                    game.away_recent_games?.slice(0, 5).map((recent_game) => {
                                        const isHome =
                                            recent_game.home_full_name === game.away_full_name;

                                        const teamScore = isHome
                                            ? recent_game.home_score
                                            : recent_game.away_score;

                                        const opponentScore = isHome
                                            ? recent_game.away_score
                                            : recent_game.home_score;

                                        const opponent = isHome
                                            ? recent_game.away_name
                                            : recent_game.home_name;

                                        if (teamScore === null || opponentScore === null) {
                                            return null;
                                        }

                                        const won = teamScore > opponentScore;
                                        const tie = teamScore === opponentScore;

                                        const statusBadgeClassName = `
                                            bg-transparent
                                            border-none
                                            px-0!
                                        `;
                                        const statusBadge = getStatusBadge(recent_game, now, statusBadgeClassName);

                                        return (
                                            <Link
                                                key={recent_game.game_id}
                                                href={`/${league}/preview/${recent_game.game_id}?date=${getLocalDate(recent_game.date)}`}
                                                target="_blank"
                                                className="
                                                    flex
                                                    items-center
                                                    justify-between
                                                    gap-2
                                                    border-t
                                                    border-zinc-800
                                                    px-3
                                                    py-2
                                                    transition
                                                    duration-150
                                                    hover:bg-zinc-800/50
                                                    active:scale-[0.99]
                                                    active:bg-zinc-800
                                                "
                                            >
                                                <div className="flex flex-col gap-1 items-start">
                                                    {(game.season_type === 1 || game.season_type === 3) && (
                                                        <div className="text-xs mb-2 text-zinc-500 tracking-wide">
                                                            {game.season_type === 1 ? "PRESEASON" : "PLAYOFFS"}
                                                        </div>
                                                    )}
                                                    <div className="text-xs text-zinc-500">
                                                        {new Date(recent_game.date).toLocaleDateString([], {
                                                            weekday: "short",
                                                            month: "short",
                                                            day: "numeric",
                                                            year: "numeric",
                                                        })}
                                                    </div>

                                                    <div className="
                                                        text-sm 
                                                        flex 
                                                        flex-col 
                                                        sm:flex-row-reverse 
                                                        sm:gap-2
                                                    ">
                                                        {statusBadge}
                                                        <div className="flex flex-row gap-2">
                                                            <span
                                                                className={
                                                                    won
                                                                        ? "text-green-400"
                                                                        : tie
                                                                            ? "text-yellow-400"
                                                                            : "text-red-400"
                                                                }
                                                            >
                                                                {won ? "W" : tie ? "T" : "L"}
                                                            </span>
                                                            <span className="text-nowrap">
                                                                {teamScore} - {opponentScore}
                                                            </span>          

                                                        </div>
                                                    </div>

                                                    <div className="text-xs text-zinc-500">
                                                        {isHome ? "vs " : "@ "}{opponent}
                                                    </div>
                                                </div>

                                                <div className="
                                                    flex 
                                                    gap-2
                                                    md:gap-4 
                                                    text-sm 
                                                    font-semibold
                                                    flex-col
                                                    md:flex-row
                                                ">
                                                    <div
                                                        className="text-center"
                                                        style={{
                                                            color: recent_game.slop_percentile !== null
                                                                ? getHeatColour(recent_game.slop_percentile)
                                                                : undefined,
                                                        }}
                                                    >
                                                        <div className="text-[10px] text-zinc-500">
                                                            SLOP
                                                        </div>
                                                        {recent_game.slop_percentile !== null
                                                            ? `${(recent_game.slop_percentile * 100).toFixed(0)}%`
                                                            : "—"}
                                                    </div>

                                                    <div
                                                        className="text-center"
                                                        style={{
                                                            color: recent_game.watchability_percentile !== null
                                                                ? getHeatColour(1 - recent_game.watchability_percentile)
                                                                : undefined,
                                                        }}
                                                    >
                                                        <div className="text-[10px] text-zinc-500">
                                                            WATCHABILITY
                                                        </div>
                                                        {recent_game.watchability_percentile !== null
                                                            ? `${(recent_game.watchability_percentile * 100).toFixed(0)}%`
                                                            : "—"}
                                                    </div>
                                                </div>
                                            </Link>
                                        );
                                    })
                                )}
                            </div>
                        </div>

                    </div>
                </section>

            </div>
        </main>
    );
}