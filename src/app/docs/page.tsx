
export default function Documentation() {
    return (
        <main className="mx-auto w-full max-w-4xl space-y-0 p-6 text-white">
            <section className="space-y-4 border-b border-zinc-800 pb-10">
                <h1 className="text-4xl font-bold tracking-tight sm:text-5xl">
                    Slop Watch
                </h1>

                <p className="text-xl font-medium text-zinc-300">
                    Predicting the sloppiest games in sports
                </p>

                <p className="max-w-3xl text-zinc-400">
                    Slop Watch uses machine learning to predict which
                    upcoming games are most likely to be boring,
                    uncompetitive, or just plain slop.
                </p>
            </section>

            <section className="space-y-3 border-b border-zinc-800 py-10">
                <h2 className="text-2xl font-bold">Slop Score</h2>
                <p className="text-zinc-400">
                    The Slop Score is a percentage that measures how likely a game
                    is to feature low-quality or uncompetitive play. Higher scores
                    indicate matchups more likely to involve predictable blowouts,
                    poor team performance, or low-scoring games.
                </p>

                <div className="max-w-full rounded-xl border border-zinc-800 bg-zinc-900/50 p-5">
                    <div className="mb-3 flex justify-between">
                        <span className="font-medium">Example Slop Score</span>
                        <span className="text-2xl font-bold text-red-400">
                            92%
                        </span>
                    </div>
                    <div className="h-3 overflow-hidden rounded-full bg-zinc-800">
                        <div className="h-full w-[92%] rounded-full bg-red-500" />
                    </div>
                </div>

                <p className="text-zinc-400">
                    Predictions consider factors like team performance,
                    competitiveness, scoring, and blowout potential.
                </p>
            </section>

            <section className="space-y-3 border-b border-zinc-800 py-10">
                <h2 className="text-2xl font-bold">Watchability</h2>
                <p className="text-zinc-400">
                    Watchability is a percentage representing how likely a game
                    is to be entertaining and worth watching. A higher percentage
                    means a more watchable matchup.
                </p>

                <div className="max-w-full rounded-xl border border-zinc-800 bg-zinc-900/50 p-5">
                    <div className="mb-3 flex justify-between">
                        <span className="font-medium">Example Watchability</span>
                        <span className="text-2xl font-bold text-emerald-400">
                            85%
                        </span>
                    </div>
                    <div className="h-3 overflow-hidden rounded-full bg-zinc-800">
                        <div className="h-full w-[85%] rounded-full bg-emerald-500" />
                    </div>
                </div>

                <p className="text-zinc-400">
                    Slop and watchability are related, but separate measurements.
                    A game can have a high Slop Score and still be entertaining.
                </p>
            </section>

            <section className="space-y-3 border-b border-zinc-800 py-10">
                <h2 className="text-2xl font-bold">How It Works</h2>
                <p className="text-zinc-400">
                    Machine learning models analyze historical games and
                    pre-game team statistics to predict upcoming Slop Scores.
                </p>
                <ul className="list-disc space-y-1 pl-6 text-zinc-400">
                    <li>Team records and recent performance</li>
                    <li>Scoring and point differentials</li>
                    <li>Historical results</li>
                    <li>Other sport-specific statistics</li>
                </ul>
                <p className="text-sm text-zinc-500">
                    Predictions aren't guarantees. Anything can happen
                    once the game starts.
                </p>
            </section>

            <section className="space-y-3 border-b border-zinc-800 py-10">
                <h2 className="text-2xl font-bold">Explore</h2>
                <p className="text-zinc-400">
                    Browse game previews for matchup details and
                    predictions, or explore team pages for statistics,
                    recent results, and upcoming games.
                </p>
            </section>

            <section className="space-y-3 border-b border-zinc-800 py-10">
                <h2 className="text-2xl font-bold">Add to Calendar</h2>
                <p className="text-zinc-400">
                    Found some premium slop? Add upcoming games to your
                    calendar to keep track of the teams, start times,
                    and predicted Slop Scores.
                </p>
            </section>

            <section className="space-y-5 border-t border-zinc-800 py-10 text-center">
                <h2 className="text-2xl font-bold">The Goal</h2>
                <p className="mx-auto max-w-xl text-lg text-zinc-300">
                    Sports are full of great games. Slop Watch helps you find
                    the ones you should <strong>not</strong> watch.
                </p>
                <a
                    href="/games"
                    className="
                        inline-flex 
                        items-center 
                        gap-2 
                        rounded-lg 
                        bg-white 
                        px-6 
                        py-3 
                        font-semibold 
                        text-black 
                        transition 
                        hover:bg-zinc-200
                        hover:text-black!
                        hover:no-underline!
                    "
                >
                    Explore Games
                    <span aria-hidden="true">→</span>
                </a>
            </section>
        </main>
    );
}
