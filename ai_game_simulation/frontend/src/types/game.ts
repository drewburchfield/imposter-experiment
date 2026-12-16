/**
 * TypeScript types for The Imposter Experiment.
 * Matches backend FastAPI / Pydantic event payloads.
 */

export type PlayerRole = 'imposter' | 'non_imposter';

export type ArchetypeId = 'sharp' | 'casual' | 'wildcard' | 'rookie';

export type LensMode = 'play' | 'xray' | 'hood';

export interface Player {
  id: string;
  name?: string;
  initials?: string;
  accent?: string;
  model: string;
  archetype?: ArchetypeId;
  role?: PlayerRole;
}

export interface ClueEvent {
  type: 'clue';
  round: number;
  player_id: string;
  player_model: string;
  role: string;
  clue: string;
  thinking: string;
  confidence: number;
  word_hypothesis?: string;
  latency_ms?: number;
}

export interface CrossExamEvent {
  type: 'cross_exam';
  exchange_index: number;
  challenger_id: string;
  challenger_name: string;
  challenger_model: string;
  target_id: string;
  target_name: string;
  target_model: string;
  target_role: string;
  question: string;
  challenger_thinking: string;
  reply: string;
  reply_thinking: string;
  word_hypothesis?: string | null;
  latency_ms?: number;
}

export interface System1AnalysisEvent {
  type: 'system1_analysis';
  model: string;
  round: number;
  player_id: string;
  clue: string;
  giveaway_probability: number;
  giveaway_confidence: number;
  is_giveaway: boolean;
  clue_quality_score: number;
  clue_quality_max: number;
  clue_quality_label: string;
  clue_quality_confidence: number;
  suspicion_scores: Record<string, number>;
  top_suspect: string | null;
  top_suspect_probability: number | null;
  top_suspect_distribution: Record<string, number>;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  questions_evaluated: number;
}

export interface VisualArtifactEvent {
  type: 'visual_artifact';
  kind: 'minds_eye' | 'case_poster';
  round: number | null;
  model: string;
  backend: string;
  filename: string;
  image_url: string;
  caption: string;
  clues_used: string[];
  latency_ms: number;
}

export interface DiscussionEvent {
  type: 'discussion';
  player_id: string;
  player_model: string;
  role: string;
  was_eliminated: boolean;
  message: string;
  tone: 'defensive' | 'proud' | 'analytical' | 'playful' | 'shocked';
  reply_to?: string | null;
  latency_ms?: number;
}

export interface System1Summary {
  model: string;
  total_calls: number;
  total_questions_evaluated: number;
  total_input_tokens: number;
  total_output_tokens: number;
  avg_latency_ms: number;
  system2_avg_latency_ms: number;
  speedup_factor: number | null;
  avg_clue_quality: number;
  final_suspicion_scores: Record<string, number>;
  top_suspects: string[];
  detection_accuracy: number;
}

export interface VoteEvent {
  type: 'vote';
  voting_round: number;
  player_id: string;
  player_model?: string;
  vote: string;
  thinking: string;
  reasoning: string;
  confidence: number;
  votes_so_far: Record<string, number>;
  total_votes_cast: number;
  total_active_players: number;
  latency_ms?: number;
}

export interface VotingRoundStartEvent {
  type: 'voting_round_start';
  voting_round: number;
  total_voting_rounds: number;
  eliminated_so_far: string[];
}

export interface EliminationEvent {
  type: 'elimination';
  voting_round: number;
  eliminated_player: string;
  was_imposter: boolean;
  vote_counts: Record<string, number>;
  remaining_imposters: number;
  was_tie?: boolean;
}

export interface ValidationErrorEvent {
  type: 'validation_error';
  player_id: string;
  clue: string;
  reason: string;
  message: string;
}

export interface GameResult {
  word: string;
  category: string;
  actual_imposters: string[];
  eliminated_players: string[];
  detection_accuracy: number;
  total_rounds: number;
  winner?: string | null;
  early_end_reason?: string | null;
  system1_summary?: System1Summary | null;
  visual_artifacts?: VisualArtifactEvent[];
}

export interface PlayerThinkingEvent {
  type: 'player_thinking';
  player_id: string;
  player_model: string;
  action: 'clue' | 'cross_exam_question' | 'cross_exam_reply' | 'vote' | 'discussion';
  player_index: number;
  total_players: number;
  voting_round?: number;
}

export interface SavedGameSummary {
  id: string;
  word: string;
  category: string;
  num_players: number;
  num_imposters: number;
  created_at: string;
  result: GameResult | null;
}

export interface SeatOverride {
  name?: string;
  model?: string;
  archetype?: ArchetypeId;
}

export interface ServerStatus {
  llm_provider: string | null;
  system1_enabled: boolean;
  system1_model: string | null;
  visuals_enabled: boolean;
  visuals_model: string | null;
  visuals_backend: string | null;
  available_models?: Record<string, { name: string; provider: string; resolved_id?: string }>;
  roster?: Array<{ name: string; initials: string; accent: string }>;
  archetypes?: Record<string, { id: ArchetypeId; label: string; short_desc: string }>;
  turnstile_site_key?: string | null;
  daily_games_remaining?: number;
}

export type GameEvent =
  | {
      type: 'game_start';
      game_id?: string;
      word?: string;
      category?: string;
      players: Player[];
      system1_enabled?: boolean;
      system1_model?: string | null;
      visuals_enabled?: boolean;
      visuals_model?: string | null;
      cross_exam_enabled?: boolean;
    }
  | { type: 'round_start'; round: number; total_rounds: number }
  | PlayerThinkingEvent
  | ClueEvent
  | System1AnalysisEvent
  | VisualArtifactEvent
  | ValidationErrorEvent
  | { type: 'round_end'; round: number }
  | { type: 'cross_exam_start'; total_exchanges: number; suspect_ids: string[] }
  | CrossExamEvent
  | { type: 'cross_exam_end' }
  | { type: 'voting_start' }
  | VotingRoundStartEvent
  | VoteEvent
  | EliminationEvent
  | { type: 'discussion_start'; total_speakers: number }
  | DiscussionEvent
  | { type: 'discussion_end' }
  | { type: 'game_complete'; result: GameResult }
  | { type: 'error'; message: string };
