"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { slugify } from "@/lib/slugify";
import TeamLogo from "@/components/TeamLogo";
import { leagues as leagueConfig } from "@/lib/leagues";
import { useParams } from "next/navigation";
import { ChevronDown, SlidersHorizontal, X } from "lucide-react";
import { getTeamLogo } from "@/lib/teamLogos";

interface SportTeamsProps {
    leagues: string[];
}

interface Team {
    name: string;
    full_name: string;
    id: string | number;
    league: string;
    standings_type: "points" | "wins" | "win_percentage";
    points: number | null;
    win_pct: number;
    team_badness: number;
    record: {
        wins: number;
        losses: number;
    };
    rank: number | null;
}

const getVisibleCount = (grid: HTMLDivElement) => {
    const columns = getComputedStyle(grid)
        .gridTemplateColumns
        .split(" ").length;

    const rows = columns === 1 ? 4 : 2;

    return columns * rows;
};

export default function SportTeams({
    leagues,
}: SportTeamsProps) {

    const params = useParams<{ league: string }>();

    const isSportPage = !leagueConfig.some(
        (item) => item.id === params.league
    );

    const [teams, setTeams] = useState<Team[]>([]);
    const [showFilters, setShowFilters] = useState(false);
    const [loading, setLoading] = useState(true);

    type SortOption =
        | "alphabetical"
        | "standing"
        | "points"
        | "win-percentage"
        | "badness";

    const [sortBy, setSortBy] = useState<SortOption>("alphabetical");

    const [sortDirection, setSortDirection] = useState<"asc" | "desc">("asc");

    const leagueKey = leagues.join(",");

    const availableSortOptions: {
        value: SortOption;
        label: string;
    }[] = [
        { value: "alphabetical", label: "Alphabetical" },
        { value: "standing", label: "Standing" },
    ];

    const allLeaguesHavePoints = teams.length > 0 &&
        leagues.every((league) =>
            teams.some(
                (team) =>
                    team.league === league &&
                    team.standings_type === "points"
            )
        );

    const allLeaguesHaveWinPercentage = teams.length > 0 &&
        leagues.every((league) =>
            teams.some(
                (team) =>
                    team.league === league &&
                    team.standings_type !== "points"
            )
        );

    if (allLeaguesHavePoints) {
        availableSortOptions.push({
            value: "points",
            label: "Points",
        });
    }

    if (allLeaguesHaveWinPercentage) {
        availableSortOptions.push({
            value: "win-percentage",
            label: "Win %",
        });
    }

    availableSortOptions.push({
        value: "badness",
        label: "Badness",
    });

    useEffect(() => {
        const controller = new AbortController();

        async function fetchTeams() {
            setLoading(true);

            try {
                const results = await Promise.allSettled(
                    leagueKey.split(",").map(async (league) => {
                        const response = await fetch(
                            `${process.env.NEXT_PUBLIC_API_URL}/api/teams?league=${encodeURIComponent(league)}`,
                            { signal: controller.signal }
                        );

                        if (!response.ok) {
                            throw new Error(`Failed to fetch ${league} teams`);
                        }

                        const data: Omit<Team, "league">[] =
                            await response.json();

                        const teamsWithLogos = await Promise.all(
                            data.map(async (team) => {
                                const logo = await getTeamLogo(
                                    league,
                                    team.id,
                                    team.name
                                );

                                return logo
                                    ? { ...team, league }
                                    : null;
                            })
                        );

                        return teamsWithLogos.filter(
                            (team): team is Omit<Team, "league"> & { league: string } =>
                                team !== null
                        );
                    })
                );

                if (controller.signal.aborted) return;

                const fetchedTeams = results.flatMap((result) =>
                    result.status === "fulfilled" ? result.value : []
                );

                setTeams(fetchedTeams);
            } catch (error) {
                if (
                    error instanceof Error &&
                    error.name !== "AbortError"
                ) {
                    console.error(error);
                }
            } finally {
                if (!controller.signal.aborted) {
                    setLoading(false);
                }
            }
        }

        if (leagueKey) {
            fetchTeams();
        } else {
            setTeams([]);
            setLoading(false);
        }

        return () => controller.abort();
    }, [leagueKey]);

    const [visibleCounts, setVisibleCounts] = useState<Record<string, number>>({});
    const requestedTeamsRef = useRef(new Set<string>());
    const versionPromiseRef = useRef<Promise<string> | null>(null);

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

    const groupedTeams = leagues.map((league) => {
        const leagueTeams = teams.filter((team) => team.league === league);

        const sortedTeams = [...leagueTeams].sort((a, b) => {
            let comparison = 0;

            switch (sortBy) {
                case "alphabetical":
                    comparison = a.full_name.localeCompare(b.full_name);
                    break;

                case "standing":
                    comparison =
                        (a.rank ?? Infinity) - (b.rank ?? Infinity);
                    break;

                case "points":
                    comparison =
                        (a.points ?? -Infinity) - (b.points ?? -Infinity);
                    break;

                case "win-percentage":
                    comparison = a.win_pct - b.win_pct;
                    break;

                case "badness":
                    comparison = a.team_badness - b.team_badness;
                    break;
            }

            if (comparison === 0) {
                comparison = a.full_name.localeCompare(b.full_name);
            }

            return sortDirection === "asc" ? comparison : -comparison;
        });

        return {
            league,
            teams: sortedTeams.slice(0, visibleCounts[league] ?? 0),
            total: leagueTeams.length,
        };
    });

    const visibleTeams = groupedTeams.flatMap(
        ({ teams }) => teams
    );

    const visibleTeamKey = visibleTeams
        .map((team) => `${team.league}:${team.id}`)
        .join(",");


    useEffect(() => {
        if (!visibleTeams.length) return;

        let cancelled = false;
        const controller = new AbortController();

        async function refreshVisibleTeams() {
            try {
                // Give cached team data time to render before
                // starting background predictions.
                await new Promise((resolve) =>
                    setTimeout(resolve, 1500)
                );

                if (cancelled) return;

                // Get the current data version once.
                if (!versionPromiseRef.current) {
                    versionPromiseRef.current = (async () => {
                        const response = await fetch(
                            `${process.env.NEXT_PUBLIC_API_URL}/api/version`,
                            {
                                cache: "no-store",
                                signal: controller.signal,
                            }
                        );

                        if (!response.ok) {
                            throw new Error("Failed to check data version.");
                        }

                        const { version } = await response.json() as any;

                        return String(version);
                    })();
                }

                let version: string;

                try {
                    version = await versionPromiseRef.current;
                } catch (error) {
                    versionPromiseRef.current = null;
                    throw error;
                }

                if (cancelled) return;

                // Process teams sequentially instead of all at once.
                for (const team of visibleTeams) {
                    if (cancelled) break;

                    const requestKey = `${team.league}:${team.id}`;

                    if (requestedTeamsRef.current.has(requestKey)) {
                        continue;
                    }

                    requestedTeamsRef.current.add(requestKey);

                    const query = new URLSearchParams({
                        id: String(team.id),
                        version,
                        refresh: "true",
                    });

                    const teamUrl =
                        `${process.env.NEXT_PUBLIC_API_URL}/api/team/${team.league}/${slugify(team.name)}?${query}`;

                    try {
                        const response = await fetch(
                            teamUrl,
                            {
                                cache: "no-store",
                                signal: controller.signal,
                            }
                        );

                        if (!response.ok) {
                            throw new Error(
                                `Failed to refresh ${team.name}: ${response.status}`
                            );
                        }

                        const data: {
                            record: Team["record"];
                            points: number;
                            win_pct: number;
                            team_badness: number;
                        } = await response.json();

                        if (cancelled) break;

                        setTeams((current) =>
                            current.map((currentTeam) =>
                                currentTeam.league === team.league &&
                                String(currentTeam.id) === String(team.id)
                                    ? {
                                        ...currentTeam,
                                        record: data.record,
                                        points: data.points,
                                        win_pct: data.win_pct,
                                        team_badness: data.team_badness,
                                    }
                                    : currentTeam
                            )
                        );

                    } catch (error) {
                        if (
                            error instanceof Error &&
                            error.name === "AbortError"
                        ) {
                            break;
                        }

                        console.error(
                            `Failed to update ${team.name}:`,
                            error
                        );

                        requestedTeamsRef.current.delete(requestKey);
                    }
                }

            } catch (error) {
                if (
                    error instanceof Error &&
                    error.name !== "AbortError"
                ) {
                    console.error(
                        "Failed to refresh visible team records:",
                        error
                    );
                }
            }
        }

        refreshVisibleTeams();

        return () => {
            cancelled = true;
            controller.abort();
        };

    }, [visibleTeamKey]);


    useEffect(() => {
        if (loading) return;

        const grids = document.querySelectorAll<HTMLDivElement>(
            "[data-team-grid]"
        );

        const observers: ResizeObserver[] = [];

        grids.forEach((grid) => {
            const league = grid.dataset.teamGrid;
            if (!league) return;

            let previousWidth = 0;

            const updateVisibleCount = () => {
                const width = grid.clientWidth;

                if (width === previousWidth) return;

                previousWidth = width;

                setVisibleCounts((prev) => ({
                    ...prev,
                    [league]: Math.max(
                        prev[league] ?? 0,
                        getVisibleCount(grid)
                    ),
                }));
            };

            updateVisibleCount();

            const observer = new ResizeObserver(updateVisibleCount);
            observer.observe(grid);

            observers.push(observer);
        });

        return () => observers.forEach((observer) => observer.disconnect());
    }, [loading, leagueKey]);

    return (
        <section className="space-y-6">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="text-2xl font-bold">Teams</h2>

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
                        {/* SORT BY */}
                        <div className="relative w-full sm:w-auto">
                            <select
                                value={sortBy}
                                onChange={(e) => {
                                    const value = e.target.value as SortOption;

                                    setSortBy(value);
                                    setSortDirection(
                                        value === "alphabetical" ? "asc" : "desc"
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
                                {availableSortOptions.map((option) => (
                                    <option key={option.value} value={option.value}>
                                        {option.label}
                                    </option>
                                ))}
                            </select>

                            <ChevronDown
                                size={16}
                                className="
                                    pointer-events-none
                                    absolute
                                    right-3
                                    top-1/2
                                    -translate-y-1/2
                                    text-zinc-400
                                "
                            />
                        </div>

                        {/* SORT DIRECTION */}
                        <button
                            type="button"
                            onClick={() =>
                                setSortDirection((current) =>
                                    current === "asc" ? "desc" : "asc"
                                )
                            }
                            tabIndex={showFilters ? 0 : -1}
                            aria-label={`Switch to ${
                                sortDirection === "asc" ? "descending" : "ascending"
                            } order`}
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
                                    ${sortDirection === "desc"
                                        ? "rotate-180"
                                        : "rotate-0"
                                    }
                                `}
                            />
                        </button>
                    </div>
                </div>
            </div>

            {loading ? (
                <div className="
                    grid
                    grid-cols-2
                    gap-4
                    sm:grid-cols-3
                    lg:grid-cols-4
                    3xl:grid-cols-6
                    5xl:grid-cols-8
                ">
                    {Array.from({ length: 8 }).map((_, index) => (
                        <div
                            key={index}
                            className="
                                flex
                                flex-col
                                items-center
                                justify-center
                                gap-3
                                rounded-xl
                                border
                                border-zinc-800
                                bg-zinc-900
                                p-5
                            "
                        >
                            <div className="h-16 w-16 rounded-full bg-zinc-800 sm:h-20 sm:w-20 skeleton-glow"/>

                            <div className="h-4 w-3/4 rounded-md bg-zinc-800 skeleton-glow"/>
                        </div>
                    ))}
                </div>
            ) : (
                <>
                    <div className="space-y-10">
                        {groupedTeams.map(({ league, teams: leagueTeams, total }) => (
                            <div key={league} className="space-y-4">
                                {isSportPage && (
                                    <Link 
                                        href={`${league}`}
                                        className="
                                            group
                                            flex
                                            gap-4
                                            flex-row
                                            justify-between
                                        "
                                    >
                                        <h3 className="
                                            text-xl 
                                            font-semibold
                                            group-hover:text-white!
                                        ">
                                            {leagueConfig.find((item) => item.id === league)?.name ?? league}
                                        </h3>

                                        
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
                                            View {leagueConfig.find((item) => item.id === league)?.name ?? league} →
                                        </div>
                                    </Link>
                                )}


                                <div
                                    data-team-grid={league}
                                    className="
                                        grid
                                        gap-4
                                        sm:grid-cols-2
                                        lg:grid-cols-3
                                        xl:grid-cols-4
                                        3xl:grid-cols-6
                                        5xl:grid-cols-8
                                    "
                                >
                                    {leagueTeams.map((team) => (
                                        <Link
                                            key={`${team.league}-${team.id}`}
                                            href={`/${team.league}/teams/${slugify(team.name)}?id=${team.id}`}
                                            target="_blank"
                                            className="
                                                group
                                                flex
                                                flex-col
                                                items-center
                                                justify-center
                                                gap-3
                                                rounded-xl
                                                border
                                                border-zinc-800
                                                bg-zinc-900
                                                p-5
                                                text-center
                                                transition
                                                hover:border-zinc-700
                                                hover:bg-zinc-800
                                            "
                                        >
                                            <span className="font-medium group-hover:underline">
                                                {team.full_name}
                                            </span>

                                            <TeamLogo
                                                league={team.league}
                                                teamId={team.id}
                                                teamName={team.name}
                                                displayName={team.full_name}
                                            />

                                            <div className="
                                                flex
                                                w-full
                                                items-stretch
                                                gap-2
                                            ">
                                                {[
                                                    {
                                                        label: "STANDING",
                                                        value: team.rank?.toString() ?? "—",
                                                    },
                                                    team.standings_type === "points"
                                                        ? {
                                                            label: "POINTS",
                                                            value: team.points?.toString() ?? "—",
                                                        }
                                                        : {
                                                            label: "WIN %",
                                                            value: `${(team.win_pct * 100).toFixed(1)}%`,
                                                        },
                                                    {
                                                        label: "BADNESS",
                                                        value: `${(team.team_badness * 100).toFixed(1)}%`,
                                                    },
                                                ].map((stat) => (
                                                    <div 
                                                        key={stat.label} 
                                                        className="
                                                            min-w-0 
                                                            flex-1 
                                                            text-center
                                                            bg-zinc-800
                                                            transition-colors
                                                            duration-200
                                                            group-hover:bg-zinc-700
                                                            rounded-lg
                                                            px-1
                                                            py-2
                                                            text-white
                                                            group-hover:text-white
                                                        "
                                                    >
                                                        <span className="
                                                            block 
                                                            truncate 
                                                            font-medium 
                                                            text-zinc-500
                                                            text-xs
                                                        ">
                                                            {stat.label}
                                                        </span>
                                                        <span className="
                                                            mt-1 
                                                            block 
                                                            truncate 
                                                            text-sm 
                                                            font-bold 
                                                            tabular-nums 
                                                            sm:text-base
                                                        ">
                                                            {stat.value}
                                                        </span>
                                                    </div>
                                                ))}
                                            </div>

                                        </Link>
                                    ))}
                                </div>

                                {total > (visibleCounts[league] ?? 0) && (
                                    <div className="flex justify-center">
                                        <button
                                            onClick={() => {
                                                const grid = document.querySelector<HTMLDivElement>(
                                                    `[data-team-grid="${league}"]`
                                                );

                                                if (!grid) return;

                                                setVisibleCounts((prev) => ({
                                                    ...prev,
                                                    [league]: Math.min(
                                                        (prev[league] ?? 0) + getVisibleCount(grid) * 1.5,
                                                        total
                                                    ),
                                                }));
                                            }}
                                            className="
                                                rounded-lg
                                                border
                                                border-zinc-700
                                                bg-zinc-900
                                                px-6
                                                py-2
                                                text-sm
                                                font-medium
                                                text-zinc-200
                                                transition
                                                hover:bg-zinc-800
                                            "
                                        >
                                            Show More
                                        </button>
                                    </div>
                                )}
                            </div>
                        ))}
                    </div>
                </>

            )}
        </section>
    );
}