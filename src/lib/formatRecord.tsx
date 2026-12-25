import { Game } from "./types";

type RecordOutcome =
    | "wins"
    | "losses"
    | "overtime_wins"
    | "overtime_losses"
    | "ties";

type RecordSide = "home" | "away";

const outcomes: {
    key: RecordOutcome;
    label: string;
}[] = [
    { key: "wins", label: "W" },
    { key: "losses", label: "L" },
    { key: "overtime_wins", label: "OTW" },
    { key: "overtime_losses", label: "OTL" },
    { key: "ties", label: "T" },
];

function getRecordValue(
    game: Game,
    side: RecordSide,
    outcome: RecordOutcome
): number | null | undefined {
    const key = `${side}_season_${outcome}`;

    const value = game[key as keyof Game];

    return typeof value === "number" ? value : undefined;
}

export function formatRecord(game: Game, side: RecordSide) {
    const record = outcomes
        .map(({ key, label }) => ({
            key,
            label,
            value: getRecordValue(game, side, key),
        }))
        .filter(({ value }) => value !== undefined);
        
    return record.map(({ key, value }, index) => (
        <div key={key} className="flex items-center">
            {index > 0 && (
                <span className="whitespace-nowrap">&nbsp;-&nbsp;</span>
            )}
            <span>{value}</span>
        </div>
    ));
}