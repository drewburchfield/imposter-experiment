import { useMemo, useState } from 'react';
import { API_BASE_URL } from '../config/api';
import { ARCHETYPE_META, formatModelLabel, getPlayerDisplay } from '../config/tablePresets';
import type {
  ClueEvent,
  CrossExamEvent,
  DiscussionEvent,
  EliminationEvent,
  GameResult,
  LensMode,
  Player,
  PlayerThinkingEvent,
  System1AnalysisEvent,
  VisualArtifactEvent,
  VoteEvent,
} from '../types/game';
import './BroadcastTable.css';

interface BroadcastTableProps {
  gameId: string | null;
  word: string;
  category: string;
  players: Player[];
  clues: ClueEvent[];
  crossExams: CrossExamEvent[];
  votes: VoteEvent[];
  eliminations: EliminationEvent[];
  discussions: DiscussionEvent[];
  system1Events: System1AnalysisEvent[];
  visualArtifacts: VisualArtifactEvent[];
  currentThinking: PlayerThinkingEvent | null;
  currentPhase: 'setup' | 'clues' | 'cross_exam' | 'voting' | 'discussion' | 'complete';
  currentRound: number;
  totalRounds: number;
  result: GameResult | null;
  lens: LensMode;
  onChangeLens: (lens: LensMode) => void;
  isPlaying: boolean;
  onTogglePlay: () => void;
  speed: number;
  onChangeSpeed: (speed: number) => void;
  isReplay: boolean;
  isBuffering: boolean;
  errorMessage: string | null;
  onNewGame: () => void;
  onGeneratePoster?: () => Promise<void>;
  isGeneratingPoster?: boolean;
  modelCatalog?: Record<string, { name: string; provider: string; resolved_id?: string }>;
}

function getSeatPositionStyle(index: number, total: number): { left: string; top: string } {
  // Symmetric clockwise placement around the oval (exact 60-degree seats for 6 players)
  const angle = -Math.PI * (2 / 3) + (index / Math.max(1, total)) * Math.PI * 2;
  const rx = total >= 9 ? 43 : 42;
  const ry = total >= 9 ? 43 : 42;
  const x = 50 + rx * Math.cos(angle);
  const y = 50 + ry * Math.sin(angle);
  return { left: `${x.toFixed(2)}%`, top: `${y.toFixed(2)}%` };
}

export function BroadcastTable({
  word,
  category,
  players,
  clues,
  crossExams,
  votes,
  eliminations,
  discussions,
  system1Events,
  visualArtifacts,
  currentThinking,
  currentPhase,
  currentRound,
  totalRounds,
  result,
  lens,
  onChangeLens,
  isPlaying,
  onTogglePlay,
  speed,
  onChangeSpeed,
  isReplay,
  isBuffering,
  errorMessage,
  onNewGame,
  onGeneratePoster,
  isGeneratingPoster = false,
  modelCatalog,
}: BroadcastTableProps) {
  const [selectedPlayerId, setSelectedPlayerId] = useState<string | null>(null);
  const [humanGuessId, setHumanGuessId] = useState<string | null>(null);
  const [railTab, setRailTab] = useState<'notes' | 'radar' | 'log'>('notes');
  const [xexamCursor, setXexamCursor] = useState<number>(0);

  const playerMap = useMemo(() => {
    const map = new Map<string, Player>();
    players.forEach((p) => map.set(p.id, p));
    return map;
  }, [players]);

  const displayOf = (pid: string) => {
    const idx = players.findIndex((p) => p.id === pid);
    return getPlayerDisplay(playerMap.get(pid), pid, idx >= 0 ? idx : 0);
  };

  const activeSelectedId = selectedPlayerId ?? players[0]?.id ?? null;
  const selectedPlayer = activeSelectedId ? playerMap.get(activeSelectedId) : undefined;
  const selectedDisplay = activeSelectedId ? displayOf(activeSelectedId) : null;

  const isComplete = currentPhase === 'complete' && result !== null;
  const revealSpoilers = lens !== 'play' || isComplete;
  const showTech = lens === 'hood';
  const isPlayAlongBeforeReveal = lens === 'play' && !isComplete;

  // Infer roles from clues, cross-exams, eliminations, and final result
  const roleByPlayer = useMemo(() => {
    const roles: Record<string, 'imposter' | 'non_imposter'> = {};
    clues.forEach((c) => {
      if (c.role === 'imposter' || c.role === 'non_imposter') {
        roles[c.player_id] = c.role;
      }
    });
    crossExams.forEach((ex) => {
      if (ex.target_role === 'imposter' || ex.target_role === 'non_imposter') {
        roles[ex.target_id] = ex.target_role;
      }
    });
    if (result) {
      result.actual_imposters.forEach((id) => {
        roles[id] = 'imposter';
      });
    }
    return roles;
  }, [clues, crossExams, result]);

  const eliminatedSet = useMemo(() => {
    const set = new Set<string>();
    eliminations.forEach((e) => set.add(e.eliminated_player));
    result?.eliminated_players.forEach((id) => set.add(id));
    return set;
  }, [eliminations, result]);

  const latestS1 = system1Events[system1Events.length - 1] ?? null;
  const latestClue = clues[clues.length - 1] ?? null;
  const latestVote = votes[votes.length - 1] ?? null;
  const latestElimination = eliminations[eliminations.length - 1] ?? null;
  const mindsEyeArt = [...visualArtifacts].reverse().find((a) => a.kind === 'minds_eye') ?? null;
  const posterArt = [...visualArtifacts].reverse().find((a) => a.kind === 'case_poster') ?? null;

  const safeXexamIndex =
    crossExams.length > 0 ? Math.min(xexamCursor, crossExams.length - 1) : 0;
  const activeXexam = crossExams[safeXexamIndex] ?? null;

  // Human showdown verdict
  const actualImposters = result?.actual_imposters ?? [];
  const imposterNames = actualImposters.map((id) => displayOf(id).name).join(', ');
  const humanHit = Boolean(humanGuessId && actualImposters.includes(humanGuessId));
  const s1Summary = result?.system1_summary ?? null;
  const s1TopId = s1Summary?.top_suspects?.[0] ?? latestS1?.top_suspect ?? null;
  const s1Hit = Boolean(s1TopId && actualImposters.includes(s1TopId));
  const tableCaught = Boolean(result && result.detection_accuracy > 0);

  const phaseOrder: Array<{ id: 'clues' | 'cross_exam' | 'voting' | 'complete'; label: string }> = [
    { id: 'clues', label: 'Clues' },
    { id: 'cross_exam', label: 'Hot Seat' },
    { id: 'voting', label: 'AI Vote' },
    { id: 'complete', label: 'Reveal' },
  ];

  const activeStageKey: 'clues' | 'cross_exam' | 'voting' | 'complete' =
    currentPhase === 'complete' || currentPhase === 'discussion'
      ? 'complete'
      : currentPhase === 'voting'
        ? 'voting'
        : currentPhase === 'cross_exam'
          ? 'cross_exam'
          : 'clues';

  const activeStageIdx = phaseOrder.findIndex((p) => p.id === activeStageKey);

  const roundCluesCount = clues.filter((c) => c.round === Math.max(1, currentRound)).length;
  const activeSeatCount = Math.max(1, players.length - eliminatedSet.size);

  const progressText = (() => {
    if (isComplete) return `${clues.length} clues · ${votes.length} votes`;
    if (currentThinking) {
      return `Turn ${currentThinking.player_index} of ${currentThinking.total_players}`;
    }
    if (currentPhase === 'clues') {
      return `${roundCluesCount} of ${activeSeatCount} clues in`;
    }
    if (currentPhase === 'cross_exam') {
      return `${crossExams.length} of 2 exchanges`;
    }
    if (currentPhase === 'voting') {
      const latestRound = latestVote?.voting_round ?? 1;
      const roundVotes = votes.filter((v) => v.voting_round === latestRound).length;
      return `${roundVotes} of ${activeSeatCount} ballots cast`;
    }
    if (currentPhase === 'discussion') {
      return `${discussions.length} reactions`;
    }
    return '';
  })();

  const stageHeadline = (() => {
    if (isComplete) {
      return result?.winner === 'civilians'
        ? `Table caught ${imposterNames}.`
        : `${imposterNames || 'The imposter'} slipped past the table.`;
    }
    if (currentThinking) {
      const thinkerName = displayOf(currentThinking.player_id).name;
      if (currentThinking.action === 'clue') return `${thinkerName} is choosing a one-word clue...`;
      if (currentThinking.action === 'cross_exam_question')
        return `${thinkerName} is putting a suspect on the Hot Seat...`;
      if (currentThinking.action === 'cross_exam_reply')
        return `${thinkerName} is defending themselves on the Hot Seat...`;
      if (currentThinking.action === 'vote') return `${thinkerName} is deciding who to vote out...`;
      return `${thinkerName} is reacting to the reveal...`;
    }
    if (currentPhase === 'cross_exam') {
      return 'Top suspects answer one direct question before the AI players vote.';
    }
    if (currentPhase === 'voting') {
      return 'The AI players are voting to kick someone off the table.';
    }
    if (currentPhase === 'discussion') {
      return 'Roles are out. The players are reacting to what just happened.';
    }
    return 'Everyone gives a one-word clue. One player does not know the secret word.';
  })();

  const selectedClues = activeSelectedId
    ? clues.filter((c) => c.player_id === activeSelectedId)
    : [];
  const selectedVotes = activeSelectedId
    ? votes.filter((v) => v.player_id === activeSelectedId)
    : [];
  const selectedCrossExams = activeSelectedId
    ? crossExams.filter(
        (ex) => ex.target_id === activeSelectedId || ex.challenger_id === activeSelectedId,
      )
    : [];

  return (
    <div className="bt-shell">
      <header className="bt-topbar">
        <div className="bt-brand">
          <img src="/brand-icon.png" alt="The Imposter Experiment v2" className="bt-brand-icon" width={36} height={36} />
          <span className="bt-title">Imposter Experiment v2</span>
          <span className={`bt-word-pill ${!revealSpoilers ? 'masked' : ''}`}>
            {revealSpoilers ? (
              <>
                Secret Word <strong>{result?.word || word || '???'}</strong>
                {category ? ` · ${category}` : ''}
              </>
            ) : (
              <>
                Secret Word <strong>Hidden</strong> · {category ? `Category: ${category}` : 'Guess Along'}
              </>
            )}
          </span>
        </div>

        <div className="bt-lens-group" role="tablist" aria-label="Viewer lens">
          {(
            [
              { id: 'play', label: 'Play Along', title: 'Secret word and thoughts stay hidden so you can guess.' },
              { id: 'xray', label: 'X-Ray', title: 'See who the imposter is, read their thoughts, and watch Instant Read.' },
              { id: 'hood', label: 'Under the Hood', title: 'Show AI model names, latency, token counts, and System 1 vs System 2 stats.' },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              title={item.title}
              aria-selected={lens === item.id}
              className={`bt-lens-btn ${lens === item.id ? 'active' : ''}`}
              onClick={() => onChangeLens(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>

        <div className="bt-top-right">
          <div className="bt-phases" aria-label="Game progress">
            {phaseOrder.map((p, idx) => (
              <span
                key={p.id}
                className={`bt-phase-pill ${
                  idx === activeStageIdx ? 'active' : idx < activeStageIdx ? 'done' : ''
                }`}
              >
                {p.label}
              </span>
            ))}
          </div>
          <button type="button" className="bt-new-btn" onClick={onNewGame}>
            New Game
          </button>
        </div>
      </header>

      <main className="bt-workspace">
        <section className="bt-stage">
          <div className={`bt-subbar ${currentThinking ? 'live-active' : ''}`}>
            <div className="bt-phase-caption">
              {currentThinking && <span className="bt-pulse-dot" aria-hidden="true" />}
              <span className={`bt-live-badge ${currentThinking ? 'thinking' : ''}`}>
                {isComplete
                  ? 'Reveal'
                  : currentPhase === 'clues'
                    ? `Round ${Math.max(1, currentRound)} of ${Math.max(1, totalRounds)} · Clues`
                    : currentPhase === 'cross_exam'
                      ? 'Hot Seat'
                      : currentPhase === 'voting'
                        ? 'AI Table Vote'
                        : currentPhase === 'discussion'
                          ? 'Table Talk'
                          : 'Dealing Seats'}
              </span>
              <span className="bt-phase-desc">{stageHeadline}</span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              {progressText && <span className="bt-progress-chip">{progressText}</span>}
              {isReplay && (
                <span style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: '#94a3b8' }}>
                  Saved Replay
                </span>
              )}
            </div>
          </div>

          {errorMessage && <div className="bt-error-banner">{errorMessage}</div>}

          {/* Elliptical Broadcast Round Table */}
          <div className="bt-table-canvas">
            <div className="bt-felt">
              {!isComplete && currentThinking && (
                <div className="bt-felt-thinking-pill">
                  <span className="bt-pulse-dot" aria-hidden="true" />
                  <span>{stageHeadline}</span>
                </div>
              )}
              {isComplete && result ? (
                <div className="bt-showdown">
                  <div className="bt-felt-label">
                    Who Caught {imposterNames || 'the Imposter'}?
                  </div>
                  <div className="bt-showdown-grid">
                    <div
                      className={`bt-score-card ${humanGuessId ? (humanHit ? 'hit' : 'miss') : ''}`}
                    >
                      <div className="bt-score-who">You</div>
                      <div className="bt-score-pick">
                        {humanGuessId ? displayOf(humanGuessId).name : 'Skipped'}
                      </div>
                      <div className="bt-score-meta">
                        {humanGuessId
                          ? humanHit
                            ? 'Nailed it'
                            : 'Fooled'
                          : 'Watched with X-Ray'}
                      </div>
                    </div>

                    <div className={`bt-score-card ${s1Summary ? (s1Hit ? 'hit' : 'miss') : ''}`}>
                      <div className="bt-score-who">
                        Instant Read {showTech ? '(Sys 1)' : ''}
                      </div>
                      <div className="bt-score-pick">
                        {s1TopId ? displayOf(s1TopId).name : 'Off'}
                      </div>
                      <div className="bt-score-meta">
                        {s1Summary
                          ? showTech
                            ? `${s1Summary.avg_latency_ms}ms · ${s1Summary.total_output_tokens} tok`
                            : `${(s1Summary.avg_latency_ms / 1000).toFixed(1)}s · ${s1Hit ? 'Caught them' : 'Missed'}`
                          : 'Not enabled'}
                      </div>
                    </div>

                    <div className={`bt-score-card ${tableCaught ? 'hit' : 'miss'}`}>
                      <div className="bt-score-who">
                        The Table {showTech ? '(Sys 2)' : ''}
                      </div>
                      <div className="bt-score-pick">
                        {result.eliminated_players.length > 0
                          ? result.eliminated_players.map((id) => displayOf(id).name).join(', ')
                          : 'No vote'}
                      </div>
                      <div className="bt-score-meta">
                        {tableCaught
                          ? `${Math.round(result.detection_accuracy * 100)}% caught`
                          : 'Talked themselves out of it'}
                      </div>
                    </div>
                  </div>

                  {posterArt ? (
                    <div className="bt-felt-art-row">
                      <img
                        src={`${API_BASE_URL}${posterArt.image_url}`}
                        alt="Case File Poster"
                        className="bt-felt-art-thumb"
                      />
                      <div className="bt-felt-art-meta">
                        <strong>Case File Poster {showTech ? '· Nano Banana 3' : ''}</strong>
                        {result.early_end_reason ||
                          `Secret word was "${result.word}". Click Instant Read to view full artwork.`}
                      </div>
                    </div>
                  ) : (
                    onGeneratePoster && (
                      <button
                        type="button"
                        className="bt-secondary-btn"
                        disabled={isGeneratingPoster}
                        onClick={onGeneratePoster}
                        style={{ marginTop: 4 }}
                      >
                        {isGeneratingPoster ? 'Generating Case Poster...' : 'Generate Case File Poster'}
                      </button>
                    )
                  )}
                </div>
              ) : currentPhase === 'cross_exam' && activeXexam ? (
                <div className="bt-xexam-box">
                  <div className="bt-xexam-pager">
                    <span>
                      Hot Seat · Watch Exchange {safeXexamIndex + 1} of {crossExams.length}
                    </span>
                    {crossExams.length > 1 && (
                      <button
                        type="button"
                        className="bt-xexam-next"
                        onClick={() => setXexamCursor((safeXexamIndex + 1) % crossExams.length)}
                      >
                        {safeXexamIndex === 0
                          ? `Read exchange 2 (${crossExams[1]?.target_name ?? 'Next'}) →`
                          : `← Back to exchange 1 (${crossExams[0]?.target_name ?? 'First'})`}
                      </button>
                    )}
                  </div>
                  <div className="bt-xexam-line">
                    <strong>{activeXexam.challenger_name} asks:</strong>
                    {activeXexam.question}
                  </div>
                  <div className="bt-xexam-line reply">
                    <strong>{activeXexam.target_name} answers:</strong>
                    {activeXexam.reply}
                  </div>
                  {revealSpoilers && activeXexam.word_hypothesis && (
                    <div style={{ fontSize: 11, color: '#fde68a', textAlign: 'center' }}>
                      Best guess so far: <strong>{activeXexam.word_hypothesis}</strong>
                    </div>
                  )}
                </div>
              ) : currentPhase === 'voting' ? (
                <div className="bt-felt-spotlight">
                  <div className="bt-felt-label">AI Table Vote</div>
                  {latestElimination ? (
                    <>
                      <div className="bt-felt-clue-word">
                        {displayOf(latestElimination.eliminated_player).name} voted out
                      </div>
                      <div className="bt-felt-speaker">
                        {revealSpoilers
                          ? latestElimination.was_imposter
                            ? 'They caught an imposter.'
                            : 'Wrong target. That player was innocent.'
                          : 'Vote locked. Reveal coming up next.'}
                      </div>
                    </>
                  ) : latestVote ? (
                    <>
                      <div className="bt-felt-clue-word" style={{ fontSize: 22 }}>
                        {displayOf(latestVote.player_id).name} → {displayOf(latestVote.vote).name}
                      </div>
                      <div className="bt-felt-speaker">“{latestVote.reasoning}”</div>
                    </>
                  ) : (
                    <div className="bt-felt-speaker">
                      The AI players are weighing the clues and Hot Seat answers...
                    </div>
                  )}
                </div>
              ) : (
                <div className="bt-felt-spotlight">
                  <div className="bt-felt-label">
                    {latestClue ? `Round ${latestClue.round} · Latest Clue` : 'Table Ready'}
                  </div>
                  {latestClue ? (
                    <>
                      <div className="bt-felt-clue-word">“{latestClue.clue}”</div>
                      <div className="bt-felt-speaker">
                        Spoken by <strong>{displayOf(latestClue.player_id).name}</strong>
                      </div>
                    </>
                  ) : (
                    <div className="bt-felt-speaker">
                      {isBuffering
                        ? 'Waiting for the first player to drop a clue...'
                        : 'Dealing secret roles around the table...'}
                    </div>
                  )}

                  {mindsEyeArt && (
                    <div className="bt-felt-art-row">
                      <img
                        src={`${API_BASE_URL}${mindsEyeArt.image_url}`}
                        alt="What the imposter pictures"
                        className={`bt-felt-art-thumb ${!revealSpoilers ? 'blurred' : ''}`}
                      />
                      <div className="bt-felt-art-meta">
                        <strong>
                          What the Imposter Pictures {showTech ? '· Nano Banana 3' : ''}
                        </strong>
                        {revealSpoilers
                          ? `Built from public clues only (Round ${mindsEyeArt.round ?? 1}).`
                          : 'Blurred in Play Along so the drawing does not spoil the secret word.'}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Dynamic Seats around the Oval */}
            {players.map((player, idx) => {
              const info = displayOf(player.id);
              const playerClues = clues.filter((c) => c.player_id === player.id);
              const rawSuspicion = latestS1?.suspicion_scores?.[player.id] ?? 0;
              const suspicionPct = Math.round(rawSuspicion * 100);
              const isSelected = activeSelectedId === player.id;
              const isThinking = currentThinking?.player_id === player.id;
              const isEliminated = eliminatedSet.has(player.id);
              const isHumanPick = humanGuessId === player.id;
              const isImposterVisible = revealSpoilers && roleByPlayer[player.id] === 'imposter';

              const ringColor = !revealSpoilers
                ? info.accent
                : suspicionPct >= 60
                  ? '#f43f5e'
                  : suspicionPct >= 25
                    ? '#f59e0b'
                    : '#2dd4bf';

              const posStyle = getSeatPositionStyle(idx, players.length);

              return (
                <button
                  key={player.id}
                  type="button"
                  style={posStyle}
                  className={`bt-seat ${players.length >= 9 ? 'compact' : ''} ${
                    isSelected ? 'selected' : ''
                  } ${isThinking ? 'thinking' : ''} ${
                    isImposterVisible ? 'imposter-revealed' : ''
                  } ${isEliminated ? 'eliminated' : ''}`}
                  onClick={() => {
                    setSelectedPlayerId(player.id);
                    setRailTab('notes');
                  }}
                >
                  <div className="bt-seat-top">
                    <div
                      className="bt-avatar"
                      style={{
                        background: info.accent,
                        boxShadow: revealSpoilers && latestS1 ? `0 0 0 3px ${ringColor}` : 'none',
                      }}
                    >
                      {info.initials}
                    </div>
                    <div style={{ minWidth: 0 }}>
                      <div className="bt-seat-name-row">
                        <span className="bt-seat-name">{info.name}</span>
                        {isThinking && <span className="bt-pill-mini thinking">Thinking</span>}
                        {isImposterVisible && <span className="bt-pill-mini imposter">Imposter</span>}
                        {isHumanPick && <span className="bt-pill-mini pick">Your Guess</span>}
                        {isEliminated && <span className="bt-pill-mini out">Out</span>}
                      </div>
                      <div className="bt-seat-sub">
                        {showTech
                          ? formatModelLabel(player.model, modelCatalog)
                          : ARCHETYPE_META[info.archetype].label}
                      </div>
                    </div>
                  </div>

                  {playerClues.length > 0 && (
                    <div className="bt-seat-clues">
                      {playerClues.map((c, ci) => (
                        <span key={`${player.id}-c-${ci}`} className="bt-clue-chip">
                          {c.clue}
                        </span>
                      ))}
                    </div>
                  )}

                  {revealSpoilers && latestS1 && (
                    <div className="bt-seat-s1-bar" title={`Instant Read: ${suspicionPct}%`}>
                      <div
                        className="bt-seat-s1-fill"
                        style={{ width: `${suspicionPct}%`, background: ringColor }}
                      />
                    </div>
                  )}
                </button>
              );
            })}
          </div>

          {/* Bottom Bar: Only asks for your guess when in Play Along before Reveal */}
          {isPlayAlongBeforeReveal ? (
            <div className="bt-action-bar play-mode">
              <div className="bt-action-copy">
                <span className="bt-action-title">
                  {humanGuessId
                    ? `Your guess: ${displayOf(humanGuessId).name} (change anytime before Reveal)`
                    : 'Your turn: Who do you think is faking it?'}
                </span>
                <span className="bt-action-sub">
                  Pick a suspect below to score yourself against Instant Read and the AI table at Reveal.
                </span>
              </div>
              <div className="bt-action-right">
                <div className="bt-guess-chips">
                  {players.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      className={`bt-guess-chip ${humanGuessId === p.id ? 'picked' : ''}`}
                      onClick={() => setHumanGuessId(p.id)}
                    >
                      {displayOf(p.id).name}
                    </button>
                  ))}
                </div>
                {!isReplay && (
                  <button type="button" className="bt-secondary-btn" onClick={onTogglePlay}>
                    {isPlaying ? 'Pause' : 'Resume'}
                  </button>
                )}
              </div>
            </div>
          ) : (
            <div className="bt-action-bar">
              <div className="bt-action-copy">
                <span className="bt-action-title">
                  {isComplete
                    ? 'Game complete: inspect any seat or Instant Read on the right.'
                    : lens === 'hood'
                      ? 'Watching Under the Hood (models, tokens, and System 1/2 stats visible)'
                      : 'Watching in X-Ray (roles and inner thoughts visible)'}
                </span>
                <span className="bt-action-sub">
                  {isComplete
                    ? 'Start a new Play Detective match if you want to guess blind next round.'
                    : 'Switch to Play Along if you want to hide spoilers and guess yourself.'}
                </span>
              </div>
              <div className="bt-action-right">
                {!isComplete && (
                  <button
                    type="button"
                    className="bt-secondary-btn"
                    onClick={() => onChangeLens('play')}
                  >
                    Guess Blind (Play Along)
                  </button>
                )}
                {!isReplay && !isComplete && (
                  <>
                    <button type="button" className="bt-secondary-btn" onClick={onTogglePlay}>
                      {isPlaying ? 'Pause' : 'Resume'}
                    </button>
                    {[0.5, 1, 2].map((s) => (
                      <button
                        key={s}
                        type="button"
                        className={`bt-secondary-btn ${speed === s ? 'active' : ''}`}
                        onClick={() => onChangeSpeed(s)}
                      >
                        {s}×
                      </button>
                    ))}
                  </>
                )}
                {isComplete && (
                  <button type="button" className="bt-primary-cta" onClick={onNewGame}>
                    Start New Game →
                  </button>
                )}
              </div>
            </div>
          )}
        </section>

        {/* Right Docked Inspector Rail */}
        <aside className="bt-rail">
          <div className="bt-rail-tabs">
            <button
              type="button"
              className={`bt-rail-tab ${railTab === 'notes' ? 'active' : ''}`}
              onClick={() => setRailTab('notes')}
            >
              Player Notes
            </button>
            <button
              type="button"
              className={`bt-rail-tab ${railTab === 'radar' ? 'active' : ''}`}
              onClick={() => setRailTab('radar')}
            >
              Instant Read
            </button>
            <button
              type="button"
              className={`bt-rail-tab ${railTab === 'log' ? 'active' : ''}`}
              onClick={() => setRailTab('log')}
            >
              Table Log
            </button>
          </div>

          <div className="bt-rail-body">
            {railTab === 'notes' && (
              <>
                {selectedDisplay && selectedPlayer && (
                  <div className="bt-card">
                    <div className="bt-card-title">
                      <span>Selected Player</span>
                      <span>{ARCHETYPE_META[selectedDisplay.archetype].label}</span>
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <strong style={{ fontSize: 18, fontFamily: 'var(--font-display)' }}>
                        {selectedDisplay.name}
                      </strong>
                      {showTech && (
                        <span style={{ fontSize: 11, color: '#94a3b8', fontFamily: 'var(--font-mono)' }}>
                          {formatModelLabel(selectedPlayer.model, modelCatalog)}
                        </span>
                      )}
                    </div>
                    {selectedClues.length > 0 && (
                      <div className="bt-seat-clues" style={{ marginTop: 10 }}>
                        {selectedClues.map((c, idx) => (
                          <span key={idx} className="bt-clue-chip">
                            R{c.round}: {c.clue}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {!revealSpoilers ? (
                  <div className="bt-locked-note">
                    <strong>Spoilers hidden in Play Along.</strong> Pick your suspect at the bottom, or switch
                    the top bar to <strong>X-Ray</strong> whenever you want to read private thoughts.
                  </div>
                ) : (
                  <>
                    {selectedClues.map((c, idx) => (
                      <div key={`clue-thought-${idx}`} className="bt-card">
                        <div className="bt-card-title">
                          <span>Round {c.round} Thought · “{c.clue}”</span>
                          <span>{c.confidence}% sure</span>
                        </div>
                        <p className="bt-quote">{c.thinking}</p>
                        {c.word_hypothesis && (
                          <div style={{ marginTop: 8, fontSize: 12, color: '#fde68a' }}>
                            Best guess so far: <strong>{c.word_hypothesis}</strong>
                          </div>
                        )}
                      </div>
                    ))}

                    {selectedCrossExams.map((ex) => (
                      <div key={`xexam-note-${ex.exchange_index}`} className="bt-card">
                        <div className="bt-card-title">
                          <span>Hot Seat Exchange #{ex.exchange_index}</span>
                          <span>
                            {ex.target_id === activeSelectedId ? 'Defending' : 'Questioning'}
                          </span>
                        </div>
                        <p className="bt-quote">
                          {ex.target_id === activeSelectedId
                            ? ex.reply_thinking
                            : ex.challenger_thinking}
                        </p>
                      </div>
                    ))}

                    {selectedVotes.map((v, idx) => (
                      <div key={`vote-thought-${idx}`} className="bt-card">
                        <div className="bt-card-title">
                          <span>AI Vote → {displayOf(v.vote).name}</span>
                          <span>{v.confidence}% sure</span>
                        </div>
                        <p className="bt-quote">{v.thinking}</p>
                      </div>
                    ))}

                    {discussions.length > 0 && (
                      <div className="bt-card">
                        <div className="bt-card-title">
                          <span>Post-Game Table Talk</span>
                        </div>
                        {discussions.map((d, idx) => (
                          <div key={idx} style={{ marginBottom: 10, fontSize: 12.5, lineHeight: 1.45 }}>
                            <strong style={{ color: '#f8fafc' }}>{displayOf(d.player_id).name}</strong>{' '}
                            <span style={{ color: '#94a3b8', fontSize: 11 }}>({d.tone})</span>: {d.message}
                          </div>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </>
            )}

            {railTab === 'radar' && (
              <>
                {!revealSpoilers ? (
                  <div className="bt-locked-note">
                    <strong>Instant Read is hidden</strong> while you play detective so it does not tip the
                    imposter. Switch to <strong>X-Ray</strong> or wait for <strong>Reveal</strong> to see
                    who the fast AI flagged.
                  </div>
                ) : (
                  <>
                    <div className="bt-card">
                      <div className="bt-card-title">
                        <span>Instant Read {showTech ? `· ${latestS1?.model || 'gemini-decision-2'}` : '· Gut Check'}</span>
                        <span style={{ color: '#5eead4' }}>
                          {latestS1
                            ? showTech
                              ? `${latestS1.latency_ms}ms · ${latestS1.output_tokens} tok`
                              : `${(latestS1.latency_ms / 1000).toFixed(1)}s read`
                            : 'Waiting...'}
                        </span>
                      </div>
                      {latestS1 ? (
                        <>
                          {Object.entries(latestS1.suspicion_scores)
                            .sort((a, b) => b[1] - a[1])
                            .map(([pid, prob]) => {
                              const pct = Math.round(prob * 100);
                              return (
                                <div key={pid} className="bt-radar-row">
                                  <span style={{ fontWeight: 600 }}>{displayOf(pid).name}</span>
                                  <div className="bt-radar-track">
                                    <div
                                      className="bt-radar-fill"
                                      style={{
                                        width: `${pct}%`,
                                        background:
                                          pct >= 60 ? '#f43f5e' : pct >= 25 ? '#f59e0b' : '#2dd4bf',
                                      }}
                                    />
                                  </div>
                                  <span
                                    style={{
                                      fontFamily: 'var(--font-mono)',
                                      textAlign: 'right',
                                    }}
                                  >
                                    {pct}%
                                  </span>
                                </div>
                              );
                            })}
                          <div style={{ fontSize: 12, color: '#cbd5e1', marginTop: 8 }}>
                            Latest clue quality: <strong>{latestS1.clue_quality_label}</strong> (
                            {latestS1.clue_quality_score.toFixed(1)}/{latestS1.clue_quality_max}) · Clue
                            leak risk: <strong>{Math.round(latestS1.giveaway_probability * 100)}%</strong>
                          </div>
                        </>
                      ) : (
                        <p className="bt-quote" style={{ color: '#94a3b8' }}>
                          Instant Read updates after every clue with zero reasoning tokens.
                        </p>
                      )}
                    </div>

                    {s1Summary && (
                      <div className="bt-card">
                        <div className="bt-card-title">
                          <span>{showTech ? 'System 1 vs System 2' : 'Gut Read vs Overthinking'}</span>
                          <span>{showTech ? s1Summary.model : 'Speed'}</span>
                        </div>
                        <div className="bt-metrics-grid">
                          <div className="bt-metric">
                            <div className="bt-metric-val">
                              {showTech
                                ? `${s1Summary.avg_latency_ms} ms`
                                : `${(s1Summary.avg_latency_ms / 1000).toFixed(1)}s`}
                            </div>
                            <div className="bt-metric-lbl">
                              {showTech
                                ? `System 1 avg (${s1Summary.total_output_tokens} output tokens)`
                                : 'Instant Read reaction'}
                            </div>
                          </div>
                          <div className="bt-metric">
                            <div className="bt-metric-val" style={{ color: '#fbbf24' }}>
                              {s1Summary.speedup_factor ? `${s1Summary.speedup_factor}×` : '—'}
                            </div>
                            <div className="bt-metric-lbl">
                              {showTech
                                ? `Faster than System 2 (${(s1Summary.system2_avg_latency_ms / 1000).toFixed(1)}s)`
                                : 'Faster than the AI table'}
                            </div>
                          </div>
                        </div>
                      </div>
                    )}

                    {visualArtifacts.map((art) => (
                      <div key={art.filename} className="bt-card">
                        <div className="bt-card-title">
                          <span>
                            {art.kind === 'case_poster'
                              ? 'Case File Poster'
                              : `What the Imposter Pictures · R${art.round ?? 1}`}
                          </span>
                          <span>{showTech ? art.model : 'Clues Only'}</span>
                        </div>
                        <img
                          src={`${API_BASE_URL}${art.image_url}`}
                          alt={art.caption}
                          className="bt-art-full"
                        />
                      </div>
                    ))}
                  </>
                )}
              </>
            )}

            {railTab === 'log' && (
              <>
                {clues.map((c, idx) => (
                  <button
                    key={`log-c-${idx}`}
                    type="button"
                    className="bt-log-item"
                    onClick={() => {
                      setSelectedPlayerId(c.player_id);
                      setRailTab('notes');
                    }}
                  >
                    <strong style={{ color: '#5eead4' }}>R{c.round}</strong>{' '}
                    <strong>{displayOf(c.player_id).name}</strong> said{' '}
                    <strong style={{ color: '#fde68a' }}>“{c.clue}”</strong>
                  </button>
                ))}

                {crossExams.map((ex) => (
                  <button
                    key={`log-x-${ex.exchange_index}`}
                    type="button"
                    className="bt-log-item"
                    onClick={() => {
                      setSelectedPlayerId(ex.target_id);
                      setRailTab('notes');
                    }}
                  >
                    <strong style={{ color: '#fbbf24' }}>Hot Seat #{ex.exchange_index}:</strong>{' '}
                    {ex.challenger_name} asked {ex.target_name}: “{ex.reply}”
                  </button>
                ))}

                {votes.map((v, idx) => (
                  <button
                    key={`log-v-${idx}`}
                    type="button"
                    className="bt-log-item"
                    onClick={() => {
                      setSelectedPlayerId(v.player_id);
                      setRailTab('notes');
                    }}
                  >
                    <strong style={{ color: '#fb7185' }}>Vote:</strong>{' '}
                    <strong>{displayOf(v.player_id).name}</strong> →{' '}
                    <strong>{displayOf(v.vote).name}</strong>: {v.reasoning}
                  </button>
                ))}

                {clues.length === 0 && (
                  <p className="bt-quote" style={{ color: '#94a3b8' }}>
                    Clues, Hot Seat exchanges, and votes will appear here as the game unfolds.
                  </p>
                )}
              </>
            )}
          </div>
        </aside>
      </main>
    </div>
  );
}
