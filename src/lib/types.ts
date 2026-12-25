import { NotificationStatus } from "@/components/NotificationBubble";

export const GAME_STATUSES = {
    UNKNOWN: -1,
    SCHEDULED: 0,
    LIVE: 1,
    FINAL: 2,
    POSTPONED: 3,
    CANCELLED: 4,
    SUSPENDED: 5,
} as const;

export const GAME_PHASES = {
    UNKNOWN: -1,
    NOT_STARTED: 0,
    REGULATION: 1,
    OVERTIME: 2,
    EXTRA_TIME: 3,
    SHOOTOUT: 4,
    PENALTIES: 5,
    HALFTIME: 6,
    INTERMISSION: 7,
} as const;

export type GameStatus =
    typeof GAME_STATUSES[keyof typeof GAME_STATUSES];

export type GamePhase =
    typeof GAME_PHASES[keyof typeof GAME_PHASES];

export type Game = {

    // Game information
    game_id: string;
    league: string;
    standings_type: "points" | "wins" | "win_percentage";
    date: string;

    month: number;
    day: number;
    year: number;

    home_id: string;
    away_id: string;

    home_name: string;
    away_name: string;

    home_full_name: string;
    away_full_name: string;

    venue_full_name: string;

    season_type: number;
    is_postseason: number;
    season: string;

    // Status
    status: GameStatus;
    game_phase: GamePhase;
    phase_detail: string | null;
    phase_remaining: number | null;

    // Score
    home_score: number | null;
    away_score: number | null;

    // Pregame Slop
    predicted_slop: number;
    actual_slop: number | null;
    slop_percentile: number | null;

    // Pregame Watchability
    predicted_watchability: number;
    actual_watchability: number | null;
    watchability_percentile: number | null;

    // Live
    live_slop: number | null;
    live_watchability: number | null;

    // Season performance
    home_standings: number | null;
    home_win_pct: number;
    home_point_diff: number;

    away_standings: number | null;
    away_win_pct: number;
    away_point_diff: number;

    // Recent performance
    home_recent_win_pct: number;
    home_recent_point_diff: number;

    away_recent_win_pct: number;
    away_recent_point_diff: number;

    // Playoffs
    home_playoff_wins: number;
    away_playoff_wins: number;
    playoff_wins: number;

    // Season record
    home_season_wins: number;
    home_season_losses: number;
    home_season_win_pct: number;
    home_season_point_diff: number;
    home_season_points: number | null;

    away_season_wins: number;
    away_season_losses: number;
    away_season_win_pct: number;
    away_season_point_diff: number;
    away_season_points: number | null;

    // Badness
    home_win_badness: number;
    away_win_badness: number;

    home_point_diff_badness: number;
    away_point_diff_badness: number;

    home_badness: number;
    away_badness: number;
    team_badness: number;

    // Scoring
    total_points: number;
    scoring_mean: number;
    scoring_std: number;
    ideal_scoring: number;
    scoring_badness: number;

    actual_margin: number;

    // Watchability components
    team_quality: number;
    competitiveness: number;
    uncompetitiveness: number;
    scoring_entertainment: number;

    team_quality_weight: number;
    competitiveness_weight: number;
    scoring_weight: number;

    uncompetitiveness_weight: number;
    team_weight: number;

    // Recent games
    home_recent_games: Game[] | null;
    away_recent_games: Game[] | null;
};

export type TeamGame = {
    game_id: string;
    date: string;

    status: GameStatus;
    game_phase: GamePhase;
    phase_detail: string | null;
    phase_remaining: number | null;

    home_name: string;
    home_full_name: string;
    away_name: string;
    away_full_name: string;
    venue_full_name: string | null;
    season: string;
    is_postseason: number;
    home_score: number | null;
    away_score: number | null;
};

export type Team = {
    team: {
        name: string;
        full_name: string;
    };
    team_badness: number;
    league: string;
    season: string;

    record: Record<string, number>;
    points?: number | null;
    standing: number | null;

    win_pct: number;
    point_diff: number;
    games_played: number;

    recent_games: Game[];
    upcoming_games: Game[];
};

export type Notification = {
    id: number;
    text: string;
    status: NotificationStatus;
    duration?: number | null;
};

export type LiveScore = {
    game_id: number;
    home_score: number | null;
    away_score: number | null;

    status: GameStatus;
    game_phase: GamePhase;
    phase_detail: string | null;
    phase_remaining: number | null;

    actual_slop: number | null;
    actual_watchability: number | null;
    watchability_percentile: number | null;
    slop_percentile: number | null;
};