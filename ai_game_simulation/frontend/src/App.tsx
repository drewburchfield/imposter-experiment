/**
 * Main App - Imposter Mystery AI Game Observer
 * Real-time observation of System 2 LLM players alongside Google's System 1
 * Gemini Decisions API (gemini-decision-1) referee and live suspicion radar.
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
  GameResult,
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
}

const WORD_PRESETS = [
  { label: 'Beach', word: 'beach', category: 'nature' },
  { label: 'Pizza', word: 'pizza', category: 'food' },
  { label: 'Piano', word: 'piano', category: 'music' },
  { label: 'Astronaut', word: 'astronaut', category: 'space' },
  { label: 'Chess', word: 'chess', category: 'games' },
];

function App() {
  const [gameId, setGameId] = useState<string | null>(null);
  const [isCreating, setIsCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [showResultsModal, setShowResultsModal] = useState(false);
  const [serverSystem1Available, setServerSystem1Available] = useState<boolean | null>(null);
  const [serverSystem1Model, setServerSystem1Model] = useState<string | null>(null);

  const [config, setConfig] = useState<GameSetupConfig>({
    word: 'beach',
    category: 'nature',
    num_players: 6,
    num_imposters: 2,
    num_rounds: 2,
    voting_rounds: 2,
    model_strategy: 'mixed',
    enable_system1: true,
  });

  // Fetch API capabilities (System 1 Gemini Decisions availability) on mount
  useEffect(() => {
    let cancelled = false;
    fetch(`${API_BASE_URL}/api/status`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!cancelled && data) {
          setServerSystem1Available(Boolean(data.system1_enabled));
          setServerSystem1Model(data.system1_model ?? null);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setServerSystem1Available(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const maxImposters = Math.min(4, Math.max(1, config.num_players - 2));

  // Keep num_imposters and voting_rounds within valid bounds whenever player/imposter count changes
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
    events,
    isPlaying,
    setIsPlaying,
    speed,
    setSpeed,
    togglePlay,
    connectionError,
  } = useGameStream(gameId);

  // Unified history selection covering both clues and votes cleanly
  const [selectedItem, setSelectedItem] = useState<SelectedHistoryItem>(null);
  const isViewingHistory = selectedItem !== null;

  // Derived gameStarted from active gameId + stream events (never gets stuck on stale events)
  const gameStarted = gameId !== null;

  const gameState = useMemo(() => {
    const players: Player[] = [];
    const clues: ClueEvent[] = [];
    const votes: VoteEvent[] = [];
    const eliminations: EliminationEvent[] = [];
    const system1Analyses: System1AnalysisEvent[] = [];
    let currentRound = 0;
    let currentVotingRound = 0;
    let totalVotingRounds = 0;
    let isVotingPhase = false;
    let system1Enabled = false;
    let system1Model: string | null = null;
    let thinkingPlayer = null as {
      playerId: string;
      model: string;
      action: 'clue' | 'vote';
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
          system1Model = event.system1_model ?? null;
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

        case 'game_complete':
          result = event.result;
          thinkingPlayer = null;
          break;
      }
    });

    return {
      players,
      clues,
      votes,
      eliminations,
      system1Analyses,
      latestSystem1: system1Analyses[system1Analyses.length - 1] ?? null,
      system1Enabled,
      system1Model,
      currentRound,
      currentVotingRound,
      totalVotingRounds,
      isVotingPhase,
      thinkingPlayer,
      result,
    };
  }, [events]);

  // Flat ordered list of inspectable items (clues followed by votes) for ArrowLeft / ArrowRight
  const inspectableItems = useMemo<Array<{ kind: 'clue' | 'vote'; index: number }>>(() => {
    const items: Array<{ kind: 'clue' | 'vote'; index: number }> = [];
    for (let i = 0; i < gameState.clues.length; i++) {
      items.push({ kind: 'clue', index: i });
    }
    for (let i = 0; i < gameState.votes.length; i++) {
      items.push({ kind: 'vote', index: i });
    }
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
    const nextPos = Math.max(0, currentPos - 1);
    setSelectedItem(inspectableItems[nextPos]);
    setIsPlaying(false);
  }, [inspectableItems, selectedItem, setIsPlaying]);

  const stepNext = useCallback(() => {
    if (inspectableItems.length === 0) return;
    if (!selectedItem) return;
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

  // Track game completion once per game
  const [gameCompletionTracked, setGameCompletionTracked] = useState(false);
  useEffect(() => {
    if (gameState.result && !gameCompletionTracked) {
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
    }
  }, [gameState.result, gameCompletionTracked, config.num_players, config.num_rounds]);

  useEffect(() => {
    if (!gameId) {
      setGameCompletionTracked(false);
    }
  }, [gameId]);

  // Keyboard navigation (active only during gameplay, ignoring interactive inputs/buttons)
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
          if (showResultsModal) {
            setShowResultsModal(false);
          } else if (isViewingHistory) {
            handleGoToLive();
          }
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
    setSelectedItem(null);
    setShowResultsModal(false);

    try {
      const apiConfig = {
        word,
        category,
        num_players: config.num_players,
        num_imposters: config.num_imposters,
        num_rounds: config.num_rounds,
        num_voting_rounds: config.voting_rounds,
        model_strategy: config.model_strategy,
        enable_system1: config.enable_system1,
      };

      const response = await fetch(`${API_BASE_URL}/api/game/create`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(apiConfig),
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
      });
    } catch (error) {
      console.error('Failed to create game:', error);
      setCreateError('Unable to reach the game server. Check that the backend is running.');
    } finally {
      setIsCreating(false);
    }
  };

  const startNewGame = useCallback(() => {
    setGameId(null);
    setSelectedItem(null);
    setShowResultsModal(false);
    setCreateError(null);
    track('new_game_clicked');
  }, []);

  const bannerError = createError || connectionError;

  const updateNumberField = (
    field: 'num_players' | 'num_imposters' | 'num_rounds' | 'voting_rounds',
    rawValue: string,
    min: number,
    max: number
  ) => {
    const parsed = Number.parseInt(rawValue, 10);
    if (Number.isNaN(parsed)) return;
    const clamped = Math.max(min, Math.min(max, parsed));
    setConfig((prev) => ({ ...prev, [field]: clamped }));
  };

  return (
    <div className="app">
      <header className="app-header">
        <div className="app-header-title">
          <h1>🎭 The Imposter Mystery - AI Observer</h1>
          <p>System 2 LLM players vs System 1 Gemini Decisions suspicion radar</p>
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
        <div className="game-setup">
          <h2>Game Setup</h2>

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
            <div className="form-group">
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
                <option value="mixed">Mixed Providers (Gemini, GPT-4o Mini, Claude, Qwen)</option>
                <option value="role-based">Role-Based (Claude Imposters vs GPT-4o Mini)</option>
                <option value="single">Single Model (All Gemini 3 Flash)</option>
              </select>
            </div>
            <div className="form-group system1-toggle-group">
              <label htmlFor="setup-system1">System 1 Radar:</label>
              <label className="checkbox-inline">
                <input
                  id="setup-system1"
                  type="checkbox"
                  checked={config.enable_system1}
                  onChange={(e) => setConfig({ ...config, enable_system1: e.target.checked })}
                />
                <span>
                  Google Decisions API ({serverSystem1Model || 'gemini-decision-1'})
                  {serverSystem1Available === false && (
                    <span className="system1-status-muted"> (set GEMINI_API_KEY on server)</span>
                  )}
                  {serverSystem1Available === true && (
                    <span className="system1-status-ready"> (ready, 0 output tokens)</span>
                  )}
                </span>
              </label>
            </div>

            <button onClick={startGame} className="start-btn" disabled={isCreating}>
              {isCreating ? 'Creating Game...' : 'Start AI Game'}
            </button>
          </div>
        </div>
      ) : (
        <>
          <GameControls
            isPlaying={isPlaying}
            speed={speed}
            currentRound={gameState.currentRound}
            totalRounds={config.num_rounds}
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
            isVotingPhase={gameState.isVotingPhase}
            currentVotingRound={gameState.currentVotingRound}
            totalVotingRounds={gameState.totalVotingRounds}
            thinkingPlayer={gameState.thinkingPlayer}
            players={gameState.players}
            currentRound={gameState.currentRound}
            totalRounds={config.num_rounds}
            word={config.word}
            category={config.category}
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
                  word={config.word}
                  system1Summary={gameState.result.system1_summary ?? null}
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
