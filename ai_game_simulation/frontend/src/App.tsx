/**
 * The Imposter Experiment - Broadcast Round Table Observer
 * Connects System 2 LLM players, System 1 Gemini Decisions (Instant Read),
 * Hot Seat pre-vote cross-examination, Nano Banana 3 visuals, and SQLite replay.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { BroadcastTable } from './components/BroadcastTable';
import { TableSetupLobby } from './components/TableSetupLobby';
import { API_BASE_URL } from './config/api';
import type { GameSetupConfig } from './config/tablePresets';
import { useGameStream } from './hooks/useGameStream';
import type {
  ClueEvent,
  CrossExamEvent,
  DiscussionEvent,
  EliminationEvent,
  GameEvent,
  GameResult,
  LensMode,
  Player,
  PlayerThinkingEvent,
  SavedGameSummary,
  ServerStatus,
  System1AnalysisEvent,
  VisualArtifactEvent,
  VoteEvent,
} from './types/game';

interface HistoryRecord {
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
}

function reconstructEventsFromHistory(record: HistoryRecord): GameEvent[] {
  const rebuilt: GameEvent[] = [];
  const players = record.game.model_config?.players ?? [];
  rebuilt.push({
    type: 'game_start',
    game_id: record.game.id,
    word: record.game.word,
    category: record.game.category,
    players,
    system1_enabled: record.actions.some((a) => a.action_type === 'system1_analysis'),
    visuals_enabled: record.actions.some((a) => a.action_type === 'visual_artifact'),
    cross_exam_enabled: record.actions.some((a) => a.action_type === 'cross_exam'),
  });

  let maxRound = 0;
  let crossExamStarted = false;
  let votingStarted = false;
  const roundVoteCounts: Record<number, Record<string, number>> = {};
  const roundVotesCast: Record<number, number> = {};
  let eliminatedCount = 0;

  for (const action of record.actions) {
    if (action.action_type === 'clue') {
      const r = action.round ?? 1;
      if (r > maxRound) {
        maxRound = r;
        rebuilt.push({
          type: 'round_start',
          round: r,
          total_rounds: record.game.result?.total_rounds ?? r,
        });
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
      rebuilt.push({
        ...(action.data as unknown as System1AnalysisEvent),
        type: 'system1_analysis',
      });
    } else if (action.action_type === 'cross_exam') {
      if (!crossExamStarted) {
        crossExamStarted = true;
        rebuilt.push({ type: 'cross_exam_start', total_exchanges: 2, suspect_ids: [] });
      }
      rebuilt.push({
        ...(action.data as unknown as CrossExamEvent),
        type: 'cross_exam',
      });
    } else if (action.action_type === 'visual_artifact') {
      rebuilt.push({
        ...(action.data as unknown as VisualArtifactEvent),
        type: 'visual_artifact',
      });
    } else if (action.action_type === 'vote') {
      if (!votingStarted) {
        votingStarted = true;
        rebuilt.push({ type: 'voting_start' });
      }
      const votingRound = Number(action.data.voting_round ?? action.round ?? 1);
      const target = String(action.data.vote ?? '');
      if (!roundVoteCounts[votingRound]) roundVoteCounts[votingRound] = {};
      if (target) {
        roundVoteCounts[votingRound][target] = (roundVoteCounts[votingRound][target] ?? 0) + 1;
      }
      roundVotesCast[votingRound] = (roundVotesCast[votingRound] ?? 0) + 1;
      rebuilt.push({
        type: 'vote',
        voting_round: votingRound,
        player_id: action.player_id,
        player_model: action.player_model,
        vote: target,
        thinking: String(action.data.thinking ?? ''),
        reasoning: String(action.data.reasoning ?? ''),
        confidence: Number(action.data.confidence ?? 0),
        votes_so_far: { ...roundVoteCounts[votingRound] },
        total_votes_cast: roundVotesCast[votingRound],
        total_active_players: Math.max(1, players.length - eliminatedCount),
      });
    } else if (action.action_type === 'elimination') {
      eliminatedCount += 1;
      const totalImposters = record.game.result?.actual_imposters.length ?? 1;
      rebuilt.push({
        type: 'elimination',
        voting_round: Number(action.data.voting_round ?? action.round ?? 1),
        eliminated_player: String(action.data.eliminated_player ?? action.player_id),
        was_imposter: Boolean(action.data.was_imposter),
        vote_counts: (action.data.vote_counts as Record<string, number>) ?? {},
        remaining_imposters: Number(
          action.data.remaining_imposters ?? Math.max(0, totalImposters - (action.data.was_imposter ? 1 : 0)),
        ),
        was_tie: Boolean(action.data.was_tie),
      });
    } else if (action.action_type === 'discussion') {
      rebuilt.push({
        ...(action.data as unknown as DiscussionEvent),
        type: 'discussion',
      });
    }
  }

  if (record.game.result) {
    rebuilt.push({ type: 'game_complete', result: record.game.result });
  }
  return rebuilt;
}

export function App() {
  const [serverStatus, setServerStatus] = useState<ServerStatus | null>(null);
  const [savedGames, setSavedGames] = useState<SavedGameSummary[]>([]);
  const [gameId, setGameId] = useState<string | null>(null);
  const [activeWord, setActiveWord] = useState('');
  const [activeCategory, setActiveCategory] = useState('');
  const [lens, setLens] = useState<LensMode>('play');

  const [replayEvents, setReplayEvents] = useState<GameEvent[] | null>(null);
  const [replayGameId, setReplayGameId] = useState<string | null>(null);
  const [extraArtifacts, setExtraArtifacts] = useState<VisualArtifactEvent[]>([]);

  const [isStarting, setIsStarting] = useState(false);
  const [isGeneratingPoster, setIsGeneratingPoster] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const sessionSeqRef = useRef(0);

  const stream = useGameStream(replayEvents ? null : gameId);
  const events = useMemo(
    () => (replayEvents ? replayEvents : stream.events),
    [replayEvents, stream.events],
  );

  const refreshSavedGames = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/api/games/list?limit=8`);
      if (res.ok) {
        const data = await res.json();
        setSavedGames(data.games ?? []);
      }
    } catch {
      // ignore offline history fetch
    }
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const res = await fetch(`${API_BASE_URL}/api/status`);
        if (res.ok && active) {
          setServerStatus(await res.json());
        }
      } catch {
        // server status optional
      }
      if (active) {
        await refreshSavedGames();
      }
    })();
    return () => {
      active = false;
    };
  }, [refreshSavedGames]);

  const handleStartGame = async (config: GameSetupConfig, initialLens: LensMode) => {
    const seq = ++sessionSeqRef.current;
    setErrorMessage(null);
    setIsStarting(true);
    setReplayEvents(null);
    setReplayGameId(null);
    setExtraArtifacts([]);
    setLens(initialLens);

    try {
      const response = await fetch(`${API_BASE_URL}/api/game/create`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          word: config.word,
          category: config.category,
          mystery_word: config.mystery_word,
          num_players: config.num_players,
          num_imposters: config.num_imposters,
          num_rounds: config.num_rounds,
          num_voting_rounds: config.voting_rounds,
          model_strategy: config.model_strategy,
          enable_system1: config.enable_system1,
          enable_cross_exam: config.enable_cross_exam,
          enable_discussion: config.enable_discussion,
          enable_visuals: config.enable_visuals,
          seat_overrides: config.seat_overrides,
          turnstile_token: config.turnstile_token,
          website_url: config.website_url,
        }),
      });

      if (!response.ok) {
        let detail = `Failed to start game (${response.status})`;
        try {
          const err = await response.json();
          if (err?.detail) {
            detail = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail);
          }
        } catch {
          // keep default message
        }
        throw new Error(detail);
      }

      const data = await response.json();
      if (seq !== sessionSeqRef.current) return;
      setActiveWord(config.mystery_word ? '' : config.word);
      setActiveCategory(data.category || config.category);
      setGameId(data.game_id);
      stream.setIsPlaying(true);
    } catch (err) {
      if (seq === sessionSeqRef.current) {
        setErrorMessage(err instanceof Error ? err.message : 'Unable to start game.');
      }
    } finally {
      if (seq === sessionSeqRef.current) {
        setIsStarting(false);
      }
    }
  };

  const handleReplayGame = async (id: string) => {
    const seq = ++sessionSeqRef.current;
    setErrorMessage(null);
    setExtraArtifacts([]);
    try {
      const res = await fetch(`${API_BASE_URL}/api/game/${id}/history`);
      if (!res.ok) throw new Error('Could not load saved game.');
      const record: HistoryRecord = await res.json();
      if (seq !== sessionSeqRef.current) return;
      setActiveWord(record.game.word);
      setActiveCategory(record.game.category);
      setGameId(null);
      setReplayGameId(id);
      setReplayEvents(reconstructEventsFromHistory(record));
      setLens('xray');
    } catch (err) {
      if (seq === sessionSeqRef.current) {
        setErrorMessage(err instanceof Error ? err.message : 'Failed to load replay.');
      }
    }
  };

  const handleNewGame = () => {
    sessionSeqRef.current += 1;
    setGameId(null);
    setReplayEvents(null);
    setReplayGameId(null);
    setExtraArtifacts([]);
    setErrorMessage(null);
    setIsGeneratingPoster(false);
    refreshSavedGames();
  };

  const derived = useMemo(() => {
    let players: Player[] = [];
    let streamWord = activeWord;
    let streamCategory = activeCategory;
    const clues: ClueEvent[] = [];
    const crossExams: CrossExamEvent[] = [];
    const votes: VoteEvent[] = [];
    const eliminations: EliminationEvent[] = [];
    const discussions: DiscussionEvent[] = [];
    const system1Events: System1AnalysisEvent[] = [];
    const visualArtifacts: VisualArtifactEvent[] = [];
    let currentThinking: PlayerThinkingEvent | null = null;
    let currentPhase: 'setup' | 'clues' | 'cross_exam' | 'voting' | 'discussion' | 'complete' =
      'setup';
    let currentRound = 0;
    let totalRounds = 2;
    let result = null as GameResult | null;

    for (const ev of events) {
      switch (ev.type) {
        case 'game_start':
          players = ev.players;
          if (ev.word) streamWord = ev.word;
          if (ev.category) streamCategory = ev.category;
          currentPhase = 'clues';
          break;
        case 'round_start':
          currentPhase = 'clues';
          currentRound = ev.round;
          totalRounds = ev.total_rounds;
          break;
        case 'player_thinking':
          currentThinking = ev;
          break;
        case 'clue':
          clues.push(ev);
          currentThinking = null;
          break;
        case 'system1_analysis':
          system1Events.push(ev);
          break;
        case 'visual_artifact':
          visualArtifacts.push(ev);
          break;
        case 'cross_exam_start':
          currentPhase = 'cross_exam';
          break;
        case 'cross_exam':
          crossExams.push(ev);
          currentThinking = null;
          break;
        case 'voting_start':
          currentPhase = 'voting';
          break;
        case 'vote':
          votes.push(ev);
          currentThinking = null;
          break;
        case 'elimination':
          eliminations.push(ev);
          currentThinking = null;
          break;
        case 'discussion_start':
          currentPhase = 'discussion';
          break;
        case 'discussion':
          discussions.push(ev);
          currentThinking = null;
          break;
        case 'game_complete':
          result = ev.result;
          currentPhase = 'complete';
          currentThinking = null;
          if (ev.result.word) streamWord = ev.result.word;
          if (ev.result.category) streamCategory = ev.result.category;
          break;
        default:
          break;
      }
    }

    const combinedArtifacts = [...visualArtifacts];
    for (const extra of extraArtifacts) {
      if (!combinedArtifacts.some((a) => a.filename === extra.filename)) {
        combinedArtifacts.push(extra);
      }
    }

    return {
      players,
      word: streamWord,
      category: streamCategory,
      clues,
      crossExams,
      votes,
      eliminations,
      discussions,
      system1Events,
      visualArtifacts: combinedArtifacts,
      currentThinking,
      currentPhase,
      currentRound,
      totalRounds,
      result,
    };
  }, [events, activeWord, activeCategory, extraArtifacts]);

  const activeSessionId = replayGameId ?? gameId;

  const handleGeneratePoster = useCallback(async () => {
    if (!activeSessionId || isGeneratingPoster) return;
    const seq = sessionSeqRef.current;
    setIsGeneratingPoster(true);
    setErrorMessage(null);
    try {
      const res = await fetch(`${API_BASE_URL}/api/game/${activeSessionId}/poster`, {
        method: 'POST',
      });
      if (seq !== sessionSeqRef.current) return;
      if (res.ok) {
        const artifact: VisualArtifactEvent = await res.json();
        if (seq === sessionSeqRef.current) {
          setExtraArtifacts((prev) => [...prev, artifact]);
        }
      } else {
        let detail = `Could not generate poster (${res.status})`;
        try {
          const err = await res.json();
          if (err?.detail && typeof err.detail === 'string') {
            detail = err.detail;
          }
        } catch {
          // keep default error detail
        }
        setErrorMessage(detail);
      }
    } catch {
      if (seq === sessionSeqRef.current) {
        setErrorMessage('Could not reach the server to generate the Case File Poster.');
      }
    } finally {
      if (seq === sessionSeqRef.current) {
        setIsGeneratingPoster(false);
      }
    }
  }, [activeSessionId, isGeneratingPoster]);

  if (!gameId && !replayEvents) {
    return (
      <TableSetupLobby
        serverStatus={serverStatus}
        savedGames={savedGames}
        isStarting={isStarting}
        errorMessage={errorMessage}
        onStartGame={handleStartGame}
        onReplayGame={handleReplayGame}
      />
    );
  }

  return (
    <BroadcastTable
      key={activeSessionId ?? 'live'}
      gameId={activeSessionId}
      word={derived.word}
      category={derived.category}
      players={derived.players}
      clues={derived.clues}
      crossExams={derived.crossExams}
      votes={derived.votes}
      eliminations={derived.eliminations}
      discussions={derived.discussions}
      system1Events={derived.system1Events}
      visualArtifacts={derived.visualArtifacts}
      currentThinking={derived.currentThinking}
      currentPhase={derived.currentPhase}
      currentRound={derived.currentRound}
      totalRounds={derived.totalRounds}
      result={derived.result}
      lens={lens}
      onChangeLens={setLens}
      isPlaying={stream.isPlaying}
      onTogglePlay={stream.togglePlay}
      speed={stream.speed}
      onChangeSpeed={stream.setSpeed}
      isReplay={Boolean(replayEvents)}
      isBuffering={stream.isBuffering}
      errorMessage={errorMessage || stream.connectionError}
      onNewGame={handleNewGame}
      onGeneratePoster={serverStatus?.visuals_enabled ? handleGeneratePoster : undefined}
      isGeneratingPoster={isGeneratingPoster}
      modelCatalog={serverStatus?.available_models}
    />
  );
}

export default App;
