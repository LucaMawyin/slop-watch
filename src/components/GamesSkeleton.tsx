
type GamesSkeletonProps = {
    showLeague?: boolean;
    count?: number;
    wrapperClassName?: string;
    live?: boolean;
};

export default function GamesSkeleton({
    showLeague = false,
    count = 12,
    live=true,
    wrapperClassName,
}: GamesSkeletonProps) {
    return (
        <div className={`
            mt-6
            grid
            auto-rows-fr
            grid-cols-1
            gap-4
            sm:grid-cols-2
            lg:grid-cols-3
            xl:grid-cols-4
            ${wrapperClassName}
        `}>
            {Array.from({ length: count }).map((_, i) => (
                <div
                    key={i}
                    className="
                        flex
                        flex-col
                        rounded-xl
                        border
                        border-zinc-800
                        bg-zinc-900
                        p-5
                        gap-3
                    "
                >
                    {/* HEADER */}
                    <div className="flex min-w-0 justify-between gap-3">
                        <div className="flex min-w-0 flex-1 flex-col gap-2">
                            {/* Date */}
                            <div className="h-4 w-36 max-w-full rounded bg-zinc-800 skeleton-glow" />

                            {/* Venue */}
                            <div className="h-4 w-40 max-w-full rounded bg-zinc-800 skeleton-glow" />
                        </div>

                        <div className="flex shrink-0 flex-col items-end gap-2">
                            {/* League */}
                            <div className="h-6 w-16 rounded bg-zinc-800 skeleton-glow" />

                            {/* Classification badge */}
                            <div className="h-6 w-24 rounded-md bg-zinc-800 skeleton-glow" />
                        </div>
                    </div>
                    
                    {/* STATUS BADGE */}
                    {live && (
                        <div className="h-5 w-20 rounded-full bg-zinc-800 skeleton-glow mb-2" />
                    )}
                    
                    {/* TEAMS */}
                    <div className="flex flex-col gap-3">
                        {/* HOME */}
                        <div className="flex items-center justify-between gap-3">
                            <div className="flex items-center gap-3 min-w-0">
                                <div className="h-8 w-8 shrink-0 rounded-full bg-zinc-800 skeleton-glow" />
                                <div className="h-5 w-32 max-w-full rounded bg-zinc-800 skeleton-glow" />
                            </div>
                            <div className="h-5 w-8 rounded bg-zinc-800 skeleton-glow" />
                        </div>

                        {/* AWAY */}
                        <div className="flex items-center justify-between gap-3">
                            <div className="flex items-center gap-3 min-w-0">
                                <div className="h-8 w-8 shrink-0 rounded-full bg-zinc-800 skeleton-glow" />
                                <div className="h-5 w-28 max-w-full rounded bg-zinc-800 skeleton-glow" />
                            </div>
                            <div className="h-5 w-8 rounded bg-zinc-800 skeleton-glow" />
                        </div>
                    </div>

                    {/* PREDICTIONS */}
                    <div className="flex flex-col gap-3 mt-auto pt-2">

                        {/* SLOP */}
                        <div className="flex items-center gap-2">
                            <div className="h-3 w-20 shrink-0 rounded bg-zinc-800 skeleton-glow" />
                            <div className="h-2 flex-1 rounded-full bg-zinc-800 skeleton-glow" />
                            <div className="h-4 w-11 rounded bg-zinc-800 skeleton-glow" />
                        </div>

                        {/* WATCHABILITY */}
                        <div className="flex items-center gap-2 mb-2">
                            <div className="h-3 w-20 shrink-0 rounded bg-zinc-800 skeleton-glow" />
                            <div className="h-2 flex-1 rounded-full bg-zinc-800 skeleton-glow" />
                            <div className="h-4 w-11 rounded bg-zinc-800 skeleton-glow" />
                        </div>
                    </div>

                    {/* ACTIONS */}
                    <div className="flex gap-2">
                        <div className="h-10 flex-1 rounded-lg bg-zinc-800 skeleton-glow" />
                        <div className="h-10 w-1/2 rounded-lg bg-zinc-800 skeleton-glow" />
                    </div>
                </div>
            ))}
        </div>
    );
}
