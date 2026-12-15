/**
 * Main App - Imposter Mystery AI Game Observer
 * Unifies System 2 LLM players, Google's System 1 Gemini Decisions radar,
 * Nano Banana 3 visual storytelling, post-game table talk, and SQLite replay.
 */

import { useState, useMemo, useEffect, useCallback } from 'react';
import { GameControls } from './components/GameControls';
import { TheaterStage } from './components/TheaterStage';
import { ImposterReveal } from './components/ImposterReveal';
import { useGameStream } from './hooks/useGameStream';
import { API_BASE_URL } from './config/api';
import type {
  Player,
  ClueEvent,
  VoteEvent,
  EliminationEvent,
  System1AnalysisEvent,
  VisualArtifactEvent,
  DiscussionEvent,
  GameEvent,
  GameResult,
  SavedGameSummary,
  SelectedHistoryItem,
} from './types/game';
import './App.css';

declare global {
  interface Window {
    posthog?: {
      capture: (event: string, properties?: Record<string, unknown>) => void;
    };
    gtag?: (command: string, action: string, params?: Record<string, unknown>) => void;
  }
}

const track = (event: string, properties?: Record<string, unknown>) => {
  window.posthog?.capture(event, properties);
  window.gtag?.('event', event, properties);
};

interface GameSetupConfig {
  word: string;
  category: string;
  num_players: number;
  num_imposters: number;
  num_rounds: number;
  voting_rounds: number;
  model_strategy: 'mixed' | 'role-based' | 'single';
  enable_system1: boolean;
  enable_discussion: boolean;
  enable_visuals: boolean;
}

interface ServerStatus {
  llm_provider: string | null;
  system1_enabled: boolean;
  system1_model: string | null;
  visuals_enabled: boolean;
  visuals_model: string | null;
  visuals_backend: string | null;
}

const WORD_PRESETS = [
  { label: 'Beach', word: 'beach', category: 'nature' },
  { label: 'Pizza', word: 'pizza', category: 'food' },
  { label: 'Piano', word: 'piano', category: 'music' },
  { label: 'Astronaut', word: 'astronaut', category: 'space' },
  { label: 'Chess', word: 'chess', category: 'games' },
];

function reconstructEventsFromHistory(record: {
  game: {
    id: string;
    word: string;
    category: string;
    model_config?: { players?: Player[]; config?: { num_rounds?: number } };
    result?: GameResult | null;
  };
  actions: Array<{
    round: number | null;
    player_id: string;
    player_model: string;
    role: string;
    action_type: string;
    data: Record<string, unknown>;
  }>;
}): GameEvent[] {
  const rebuilt: GameEvent[] = [];
  const players = record.game.model_config?.players ?? [];
  rebuilt.push({
    type: 'game_start',
    game_id: record.game.id,
    players,
    system1_enabled: record.actions.some((a) => a.action_type === 'system1_analysis'),
    visuals_enabled: record.actions.some((a) => a.action_type === 'visual_artifact'),
  });

  let maxRound = 0;
  let votingStarted = false;

  for (const action of record.actions) {
    if (action.action_type === 'clue') {
      const r = action.round ?? 1;
      if (r > maxRound) {
        maxRound = r;
        rebuilt.push({ type: 'round_start', round: r, total_rounds: record.game.result?.total_rounds ?? r });
      }
      rebuilt.push({
        type: 'clue',
        round: r,
        player_id: action.player_id,
        player_model: action.player_model,
        role: action.role,
        clue: String(action.data.clue ?? ''),
        thinking: String(action.data.thinking ?? ''),
        confidence: Number(action.data.confidence ?? 0),
        word_hypothesis: action.data.word_hypothesis ? String(action.data.word_hypothesis) : undefined,
      });
    } else if (action.action_type === 'system1_analysis') {
      rebuilt.push(action.data as unknown as System1AnalysisEvent);
    } else if (action.action_type === 'visual_artifact') {
      rebuilt.push(action.data as unknown as VisualArtifactEvent);
    } else if (action.action_type === 'vote') {
      if (!votingStarted) {
        votingStarted = true;
        rebuilt.push({ type: 'voting_start' });
      }
      rebuilt.push({
        type: 'vote',
        voting_round: Number(action.data.voting_round ?? action.round ?? 1),
        player_id: action.player_id,
        player_model: action.player_model,
        vote: String(action.data.vote ?? ''),
        thinking: String(action.data.thinking ?? ''),
        reasoning: String(action.data.reasoning ?? ''),
        confidence: Number(action.data.confidence ?? 0),
        votes_so_far: {},
        total_votes_cast: 0,
        total_active_players: players.length,
      });
    } else if (action.action_type === 'discussion') {
      rebuilt.push(action.data as unknown as DiscussionEvent);
    }
  }

  if (record.game.result) {
    rebuilt.push({ type: 'game_complete', result: record.game.result });
  }
  return rebuilt;
}

function App() {
  const [gameId, setGameId] = useState<string | null>(null);
  const [replayEvents, setReplayEvents] = useState<GameEvent[] | null>(null);
  const [replayMeta, setReplayMeta] = useState<{ word: string; category: string; totalRounds: number } | null>(null);
  const [recentGames, setRecentGames] = useState<SavedGameSummary[]>([]);
  const [isCreating, setIsCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [showResultsModal, setShowResultsModal] = useState(false);
  const [serverStatus, setServerStatus] = useState<ServerStatus | null>(null);

  const [config, setConfig] = useState<GameSetupConfig>({
    word: 'beach',
    category: 'nature',
    num_players: 6,
    num_imposters: 2,
    num_rounds: 2,
    voting_rounds: 2,
    model_strategy: 'mixed',
    enable_system1: true,
    enable_discussion: true,
    enable_visuals: true,
  });

  const refreshRecentGames = useCallback(() => {
    fetch(`${API_BASE_URL}/api/games/list?limit=8`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data?.games) setRecentGames(data.games);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetch(`${API_BASE_URL}/api/status`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!cancelled && data) {
          setServerStatus({
            llm_provider: data.llm_provider ?? null,
            system1_enabled: Boolean(data.system1_enabled),
            system1_model: data.system1_model ?? null,
            visuals_enabled: Boolean(data.visuals_enabled),
            visuals_model: data.visuals_model ?? null,
            visuals_backend: data.visuals_backend ?? null,
          });
        }
      })
      .catch(() => {});
    refreshRecentGames();
    return () => {
      cancelled = true;
    };
  }, [refreshRecentGames]);

  const maxImposters = Math.min(4, Math.max(1, config.num_players - 2));

  useEffect(() => {
    setConfig((prev) => {
      const clampedImposters = Math.max(1, Math.min(prev.num_imposters, Math.min(4, prev.num_players - 2)));
      const clampedVoting = Math.max(1, Math.min(prev.voting_rounds || 1, clampedImposters));
      if (clampedImposters !== prev.num_imposters || clampedVoting !== prev.voting_rounds) {
        return { ...prev, num_imposters: clampedImposters, voting_rounds: clampedVoting };
      }
      return prev;
    });
  }, [config.num_players, config.num_imposters]);

  const {
    events: liveEvents,
    isPlaying,
    setIsPlaying,
    speed,
    setSpeed,
    togglePlay,
    connectionError,
  } = useGameStream(gameId);

  const events = replayEvents ?? liveEvents;
  const [selectedItem, setSelectedItem] = useState<SelectedHistoryItem>(null);
  const isViewingHistory = selectedItem !== null;
  const gameStarted = gameId !== null || replayEvents !== null;

  const gameState = useMemo(() => {
    const players: Player[] = [];
    const clues: ClueEvent[] = [];
    const votes: VoteEvent[] = [];
    const eliminations: EliminationEvent[] = [];
    const system1Analyses: System1AnalysisEvent[] = [];
    const visualArtifacts: VisualArtifactEvent[] = [];
    const discussions: DiscussionEvent[] = [];
    let currentRound = 0;
    let currentVotingRound = 0;
    let totalVotingRounds = 0;
    let isVotingPhase = false;
    let isDiscussionPhase = false;
    let system1Enabled = false;
    let visualsEnabled = false;
    let thinkingPlayer = null as {
      playerId: string;
      model: string;
      action: 'clue' | 'vote' | 'discussion';
      index: number;
      total: number;
    } | null;
    let result = null as GameResult | null;

    events.forEach((event) => {
      switch (event.type) {
        case 'game_start':
          players.length = 0;
          players.push(...event.players);
          system1Enabled = Boolean(event.system1_enabled);
          visualsEnabled = Boolean(event.visuals_enabled);
          break;
        case 'round_start':
          currentRound = event.round;
          thinkingPlayer = null;
          break;
        case 'player_thinking':
          thinkingPlayer = {
            playerId: event.player_id,
            model: event.player_model,
            action: event.action,
            index: event.player_index,
            total: event.total_players,
          };
          break;
        case 'clue':
          clues.push(event);
          thinkingPlayer = null;
          break;
        case 'system1_analysis':
          system1Analyses.push(event);
          break;
        case 'visual_artifact':
          visualArtifacts.push(event);
          break;
        case 'voting_start':
          isVotingPhase = true;
          thinkingPlayer = null;
          break;
        case 'voting_round_start':
          currentVotingRound = event.voting_round;
          totalVotingRounds = event.total_voting_rounds;
          thinkingPlayer = null;
          break;
        case 'vote':
          votes.push(event);
          thinkingPlayer = null;
          break;
        case 'elimination':
          eliminations.push(event);
          break;
        case 'discussion_start':
          isDiscussionPhase = true;
          thinkingPlayer = null;
          break;
        case 'discussion':
          discussions.push(event);
          thinkingPlayer = null;
          break;
        case 'discussion_end':
          isDiscussionPhase = false;
          thinkingPlayer = null;
          break;
        case 'game_complete':
          result = event.result;
          thinkingPlayer = null;
          break;
      }
    });

    const casePoster =
      visualArtifacts.find((a) => a.kind === 'case_poster') ??
      result?.visual_artifacts?.find((a) => a.kind === 'case_poster') ??
      null;

    return {
      players,
      clues,
      votes,
      eliminations,
      system1Analyses,
      latestSystem1: system1Analyses[system1Analyses.length - 1] ?? null,
      visualArtifacts,
      casePoster,
      discussions,
      system1Enabled,
      visualsEnabled,
      currentRound,
      currentVotingRound,
      totalVotingRounds,
      isVotingPhase,
      isDiscussionPhase,
      thinkingPlayer,
      result,
    };
  }, [events]);

  const inspectableItems = useMemo<Array<{ kind: 'clue' | 'vote'; index: number }>>(() => {
    const items: Array<{ kind: 'clue' | 'vote'; index: number }> = [];
    for (let i = 0; i < gameState.clues.length; i++) items.push({ kind: 'clue', index: i });
    for (let i = 0; i < gameState.votes.length; i++) items.push({ kind: 'vote', index: i });
    return items;
  }, [gameState.clues.length, gameState.votes.length]);

  const selectClue = useCallback(
    (index: number) => {
      setSelectedItem({ kind: 'clue', index });
      setIsPlaying(false);
      track('clue_inspected', { clue_index: index });
    },
    [setIsPlaying]
  );

  const selectVote = useCallback(
    (index: number) => {
      setSelectedItem({ kind: 'vote', index });
      setIsPlaying(false);
      track('vote_inspected', { vote_index: index });
    },
    [setIsPlaying]
  );

  const handleGoToLive = useCallback(() => {
    setSelectedItem(null);
    setIsPlaying(true);
  }, [setIsPlaying]);

  const stepPrev = useCallback(() => {
    if (inspectableItems.length === 0) return;
    const currentPos = selectedItem
      ? inspectableItems.findIndex(
          (item) => item.kind === selectedItem.kind && item.index === selectedItem.index
        )
      : inspectableItems.length - 1;
    setSelectedItem(inspectableItems[Math.max(0, currentPos - 1)]);
    setIsPlaying(false);
  }, [inspectableItems, selectedItem, setIsPlaying]);

  const stepNext = useCallback(() => {
    if (inspectableItems.length === 0 || !selectedItem) return;
    const currentPos = inspectableItems.findIndex(
      (item) => item.kind === selectedItem.kind && item.index === selectedItem.index
    );
    if (currentPos >= 0 && currentPos < inspectableItems.length - 1) {
      setSelectedItem(inspectableItems[currentPos + 1]);
      setIsPlaying(false);
    } else {
      setSelectedItem(null);
    }
  }, [inspectableItems, selectedItem, setIsPlaying]);

  const [gameCompletionTracked, setGameCompletionTracked] = useState(false);
  useEffect(() => {
    if (gameState.result && !gameCompletionTracked && !replayEvents) {
      const result = gameState.result;
      track('game_completed', {
        detection_accuracy: result.detection_accuracy,
        imposters_caught: result.eliminated_players.filter((p) =>
          result.actual_imposters.includes(p)
        ).length,
        total_imposters: result.actual_imposters.length,
        num_players: config.num_players,
        num_rounds: config.num_rounds,
        system1_used: Boolean(result.system1_summary),
      });
      setGameCompletionTracked(true);
      refreshRecentGames();
    }
  }, [gameState.result, gameCompletionTracked, replayEvents, config.num_players, config.num_rounds, refreshRecentGames]);

  useEffect(() => {
    if (!gameId) setGameCompletionTracked(false);
  }, [gameId]);

  useEffect(() => {
    if (!gameStarted) return;

    const handleKeyDown = (e: KeyboardEvent) => {
      if (
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLTextAreaElement ||
        e.target instanceof HTMLSelectElement ||
        e.target instanceof HTMLButtonElement
      ) {
        return;
      }

      switch (e.code) {
        case 'Space':
          e.preventDefault();
          togglePlay();
          break;
        case 'ArrowLeft':
          e.preventDefault();
          stepPrev();
          break;
        case 'ArrowRight':
          e.preventDefault();
          stepNext();
          break;
        case 'Escape':
          e.preventDefault();
          if (showResultsModal) setShowResultsModal(false);
          else if (isViewingHistory) handleGoToLive();
          break;
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [gameStarted, togglePlay, stepPrev, stepNext, handleGoToLive, isViewingHistory, showResultsModal]);

  const startGame = async () => {
    if (isCreating) return;
    const word = config.word.trim();
    const category = config.category.trim();
    if (!word || !category) {
      setCreateError('Enter both a secret word and a category before starting.');
      return;
    }

    setIsCreating(true);
    setCreateError(null);
    setReplayEvents(null);
    setReplayMeta(null);
    setSelectedItem(null);
    setShowResultsModal(false);

    try {
      const response = await fetch(`${API_BASE_URL}/api/game/create`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          word,
          category,
          num_players: config.num_players,
          num_imposters: config.num_imposters,
          num_rounds: config.num_rounds,
          num_voting_rounds: config.voting_rounds,
          model_strategy: config.model_strategy,
          enable_system1: config.enable_system1,
          enable_discussion: config.enable_discussion,
          enable_visuals: config.enable_visuals,
        }),
      });

      const data = await response.json().catch(() => null);
      if (!response.ok || !data?.game_id) {
        const detail =
          typeof data?.detail === 'string'
            ? data.detail
            : Array.isArray(data?.detail)
              ? data.detail.map((d: { msg?: string }) => d.msg).filter(Boolean).join('; ')
              : `Server returned HTTP ${response.status}`;
        setCreateError(detail);
        return;
      }

      setGameId(data.game_id);
      track('game_started', {
        word,
        category,
        num_players: config.num_players,
        num_imposters: config.num_imposters,
        num_rounds: config.num_rounds,
        voting_rounds: config.voting_rounds,
        model_strategy: config.model_strategy,
        system1_enabled: Boolean(data.system1_enabled),
        visuals_enabled: Boolean(data.visuals_enabled),
      });
    } catch (error) {
      console.error('Failed to create game:', error);
      setCreateError('Unable to reach the game server. Check that the backend is running.');
    } finally {
      setIsCreating(false);
    }
  };

  const openSavedGame = async (savedId: string) => {
    try {
      setCreateError(null);
      const res = await fetch(`${API_BASE_URL}/api/game/${savedId}/history`);
      if (!res.ok) {
        setCreateError('Unable to load saved game history.');
        return;
      }
      const record = await res.json();
      setGameId(null);
      setSelectedItem(null);
      setShowResultsModal(false);
      setReplayMeta({
        word: record.game.word,
        category: record.game.category,
        totalRounds: record.game.result?.total_rounds ?? 1,
      });
      setReplayEvents(reconstructEventsFromHistory(record));
    } catch {
      setCreateError('Failed to fetch saved game history.');
    }
  };

  const startNewGame = useCallback(() => {
    setGameId(null);
    setReplayEvents(null);
    setReplayMeta(null);
    setSelectedItem(null);
    setShowResultsModal(false);
    setCreateError(null);
    refreshRecentGames();
    track('new_game_clicked');
  }, [refreshRecentGames]);

  const bannerError = createError || connectionError;
  const activeWord = replayMeta?.word ?? config.word;
  const activeCategory = replayMeta?.category ?? config.category;
  const activeTotalRounds = replayMeta?.totalRounds ?? config.num_rounds;

  const updateNumberField = (
    field: 'num_players' | 'num_imposters' | 'num_rounds' | 'voting_rounds',
    rawValue: string,
    min: number,
    max: number
  ) => {
    const parsed = Number.parseInt(rawValue, 10);
    if (Number.isNaN(parsed)) return;
    setConfig((prev) => ({ ...prev, [field]: Math.max(min, Math.min(max, parsed)) }));
  };

  return (
    <div className="app">
      <header className="app-header">
        <div className="app-header-title">
          <h1>🎭 The Imposter Mystery - AI Observer</h1>
          <p>System 2 LLM players, System 1 Gemini Decisions radar &amp; Nano Banana 3 visuals</p>
        </div>
        <div className="header-links">
          <a href="/simulator" className="cta-button" title="Monte Carlo probability simulator">
            <svg height="22" width="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M3 3v18h18" />
              <path d="M7 16l4-8 4 4 6-10" />
            </svg>
            Monte Carlo Probability Simulator
          </a>
          <a
            href="https://github.com/drewburchfield/imposter-experiment"
            target="_blank"
            rel="noopener noreferrer"
            className="header-link github-link"
            aria-label="View on GitHub"
          >
            <svg height="28" width="28" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
              <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
            </svg>
          </a>
        </div>
      </header>

      {bannerError && (
        <div className="error-banner" role="alert">
          <span className="error-icon">⚠️</span>
          <span className="error-message">{bannerError}</span>
          {gameStarted && (
            <button className="error-action" onClick={startNewGame}>
              Start New Game
            </button>
          )}
        </div>
      )}

      {!gameStarted ? (
        <div className="setup-stack">
          <div className="game-setup">
            <h2>Game Setup</h2>

            {serverStatus && (
              <div className="capabilities-bar">
                <span className="cap-pill">
                  Players: {serverStatus.llm_provider || 'unconfigured'}
                </span>
                <span className={`cap-pill ${serverStatus.system1_enabled ? 'ready' : ''}`}>
                  System 1: {serverStatus.system1_enabled ? serverStatus.system1_model : 'off'}
                </span>
                <span className={`cap-pill ${serverStatus.visuals_enabled ? 'ready' : ''}`}>
                  Visuals: {serverStatus.visuals_enabled ? serverStatus.visuals_model : 'off'}
                </span>
              </div>
            )}

            <div className="preset-bar">
              <span className="preset-label">Quick words:</span>
              {WORD_PRESETS.map((preset) => (
                <button
                  key={preset.word}
                  type="button"
                  className={`preset-chip ${config.word === preset.word ? 'active' : ''}`}
                  onClick={() => setConfig((prev) => ({ ...prev, word: preset.word, category: preset.category }))}
                >
                  {preset.label}
                </button>
              ))}
            </div>

            <div className="setup-form">
              <div className="form-group">
                <label htmlFor="setup-word">Secret Word:</label>
                <input
                  id="setup-word"
                  type="text"
                  maxLength={40}
                  value={config.word}
                  onChange={(e) => setConfig({ ...config, word: e.target.value })}
                />
              </div>
              <div className="form-group">
                <label htmlFor="setup-category">Category:</label>
                <input
                  id="setup-category"
                  type="text"
                  maxLength={40}
                  value={config.category}
                  onChange={(e) => setConfig({ ...config, category: e.target.value })}
                />
              </div>
              <div className="form-group">
                <label htmlFor="setup-players">Players:</label>
                <input
                  id="setup-players"
                  type="number"
                  value={config.num_players}
                  onChange={(e) => updateNumberField('num_players', e.target.value, 4, 12)}
                  min={4}
                  max={12}
                />
              </div>
              <div className="form-group">
                <label htmlFor="setup-imposters">Imposters:</label>
                <input
                  id="setup-imposters"
                  type="number"
                  value={config.num_imposters}
                  onChange={(e) => updateNumberField('num_imposters', e.target.value, 1, maxImposters)}
                  min={1}
                  max={maxImposters}
                />
                <span className="form-hint">(max: {maxImposters})</span>
              </div>
              <div className="form-group">
                <label htmlFor="setup-rounds">Clue Rounds:</label>
                <input
                  id="setup-rounds"
                  type="number"
                  value={config.num_rounds}
                  onChange={(e) => updateNumberField('num_rounds', e.target.value, 1, 5)}
                  min={1}
                  max={5}
                />
              </div>
              <div className="form-group">
                <label htmlFor="setup-voting-rounds">Voting Rounds:</label>
                <input
                  id="setup-voting-rounds"
                  type="number"
                  value={config.voting_rounds}
                  onChange={(e) =>
                    updateNumberField('voting_rounds', e.target.value, 1, config.num_imposters)
                  }
                  min={1}
                  max={config.num_imposters}
                />
                <span className="form-hint">(max: {config.num_imposters})</span>
              </div>
              <div className="form-group full-width">
                <label htmlFor="setup-strategy">Model Mix:</label>
                <select
                  id="setup-strategy"
                  value={config.model_strategy}
                  onChange={(e) =>
                    setConfig({
                      ...config,
                      model_strategy: e.target.value as GameSetupConfig['model_strategy'],
                    })
                  }
                >
                  <option value="mixed">Mixed Providers (Gemini, GPT, Claude, Qwen/GLM)</option>
                  <option value="role-based">Role-Based (Claude Imposters vs GPT Civilians)</option>
                  <option value="single">Single Model (All Gemini 3 Flash)</option>
                </select>
              </div>

              <div className="feature-toggles full-width">
                <label className="checkbox-inline">
                  <input
                    type="checkbox"
                    checked={config.enable_system1}
                    onChange={(e) => setConfig({ ...config, enable_system1: e.target.checked })}
                  />
                  <span>
                    ⚡ System 1 Suspicion Radar ({serverStatus?.system1_model || 'gemini-decision-1'})
                  </span>
                </label>
                <label className="checkbox-inline">
                  <input
                    type="checkbox"
                    checked={config.enable_visuals}
                    onChange={(e) => setConfig({ ...config, enable_visuals: e.target.checked })}
                  />
                  <span>
                    🎨 Nano Banana 3 Visuals ({serverStatus?.visuals_model || 'gemini-nano-banana-3'})
                  </span>
                </label>
                <label className="checkbox-inline">
                  <input
                    type="checkbox"
                    checked={config.enable_discussion}
                    onChange={(e) => setConfig({ ...config, enable_discussion: e.target.checked })}
                  />
                  <span>💬 Post-Game Popcorn Discussion</span>
                </label>
              </div>

              <button onClick={startGame} className="start-btn" disabled={isCreating}>
                {isCreating ? 'Creating Game...' : 'Start AI Game'}
              </button>
            </div>
          </div>

          {recentGames.length > 0 && (
            <div className="recent-games-panel">
              <h3>📜 Past Games (Replay)</h3>
              <div className="recent-games-list">
                {recentGames.map((g) => (
                  <button
                    key={g.id}
                    type="button"
                    className="recent-game-card"
                    onClick={() => openSavedGame(g.id)}
                  >
                    <div className="recent-game-top">
                      <span className="recent-word">&ldquo;{g.word}&rdquo;</span>
                      <span className="recent-cat">{g.category}</span>
                    </div>
                    <div className="recent-game-meta">
                      <span>{g.num_players}p · {g.num_imposters} imp</span>
                      {g.result && (
                        <span className="recent-acc">
                          {Math.round(g.result.detection_accuracy * 100)}% caught
                        </span>
                      )}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      ) : (
        <>
          <GameControls
            isPlaying={isPlaying}
            speed={speed}
            currentRound={gameState.currentRound}
            totalRounds={activeTotalRounds}
            onTogglePlay={() => {
              togglePlay();
              track('playback_toggled', { action: isPlaying ? 'pause' : 'play' });
            }}
            onSpeedChange={(newSpeed) => {
              setSpeed(newSpeed);
              track('speed_changed', { speed: newSpeed });
            }}
            gameComplete={Boolean(gameState.result)}
            onShowResults={() => {
              setShowResultsModal(true);
              track('results_modal_opened');
            }}
            onNewGame={startNewGame}
          />

          <TheaterStage
            currentClue={gameState.clues[gameState.clues.length - 1] || null}
            allClues={gameState.clues}
            allVotes={gameState.votes}
            currentVote={gameState.votes[gameState.votes.length - 1] || null}
            allEliminations={gameState.eliminations}
            latestSystem1={gameState.latestSystem1}
            system1Analyses={gameState.system1Analyses}
            system1Enabled={gameState.system1Enabled}
            visualArtifacts={gameState.visualArtifacts}
            discussions={gameState.discussions}
            isVotingPhase={gameState.isVotingPhase}
            isDiscussionPhase={gameState.isDiscussionPhase}
            currentVotingRound={gameState.currentVotingRound}
            totalVotingRounds={gameState.totalVotingRounds}
            thinkingPlayer={gameState.thinkingPlayer}
            players={gameState.players}
            currentRound={gameState.currentRound}
            totalRounds={activeTotalRounds}
            word={activeWord}
            category={activeCategory}
            selectedItem={selectedItem}
            isViewingHistory={isViewingHistory}
            onSelectClue={selectClue}
            onSelectVote={selectVote}
            onGoToLive={handleGoToLive}
            onShowResults={() => setShowResultsModal(true)}
            gameComplete={Boolean(gameState.result)}
            earlyEndReason={gameState.result?.early_end_reason ?? null}
          />

          {showResultsModal && gameState.result && (
            <div className="results-modal-overlay" onClick={() => setShowResultsModal(false)}>
              <div className="results-modal" onClick={(e) => e.stopPropagation()}>
                <button className="modal-close-btn" onClick={() => setShowResultsModal(false)}>
                  ✕
                </button>
                <ImposterReveal
                  imposters={gameState.result.actual_imposters}
                  eliminated={gameState.result.eliminated_players}
                  players={gameState.players}
                  detectionAccuracy={gameState.result.detection_accuracy}
                  word={activeWord}
                  system1Summary={gameState.result.system1_summary ?? null}
                  casePoster={gameState.casePoster}
                />
                <div className="modal-actions">
                  <button className="modal-new-game-btn" onClick={startNewGame}>
                    🎭 New Game
                  </button>
                  <button className="modal-dismiss-btn" onClick={() => setShowResultsModal(false)}>
                    Review Game History
                  </button>
                </div>
              </div>
            </div>
          )}
        </>
      )}

      <footer className="site-footer">
        Created by Drew Burchfield &amp; Leah Alisago (my niece)
      </footer>
    </div>
  );
}

export default App;
