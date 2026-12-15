/**
 * TheaterStage - Main gameplay view with clue + thinking spotlight,
 * live System 1 (Google Gemini Decisions API) Suspicion Radar, and history timeline.
 */

import React, { useRef } from 'react';
import type {
  ClueEvent,
  VoteEvent,
  EliminationEvent,
  System1AnalysisEvent,
  VisualArtifactEvent,
  DiscussionEvent,
  Player,
  SelectedHistoryItem,
} from '../types/game';
import { API_BASE_URL } from '../config/api';
import './TheaterStage.css';

interface TheaterStageProps {
  currentClue: ClueEvent | null;
  allClues: ClueEvent[];
  currentVote: VoteEvent | null;
  allVotes: VoteEvent[];
  allEliminations: EliminationEvent[];
  latestSystem1: System1AnalysisEvent | null;
  system1Analyses: System1AnalysisEvent[];
  system1Enabled: boolean;
  visualArtifacts: VisualArtifactEvent[];
  discussions: DiscussionEvent[];
  isVotingPhase: boolean;
  isDiscussionPhase: boolean;
  currentVotingRound: number;
  totalVotingRounds: number;
  thinkingPlayer: {
    playerId: string;
    model: string;
    action: 'clue' | 'vote' | 'discussion';
    index: number;
    total: number;
  } | null;
  players: Player[];
  currentRound: number;
  totalRounds: number;
  word: string;
  category: string;
  selectedItem: SelectedHistoryItem;
  isViewingHistory: boolean;
  onSelectClue: (index: number) => void;
  onSelectVote: (index: number) => void;
  onGoToLive: () => void;
  onShowResults: () => void;
  gameComplete?: boolean;
  earlyEndReason?: string | null;
}

function formatPlayerNumber(playerId: string): string {
  return playerId.replace(/^Player_/, '');
}

export const TheaterStage: React.FC<TheaterStageProps> = ({
  currentClue,
  allClues,
  currentVote,
  allVotes,
  allEliminations,
  latestSystem1,
  system1Analyses,
  system1Enabled,
  visualArtifacts,
  discussions,
  isVotingPhase,
  isDiscussionPhase,
  currentVotingRound,
  totalVotingRounds,
  thinkingPlayer,
  players,
  currentRound,
  totalRounds,
  word,
  category,
  selectedItem,
  isViewingHistory,
  onSelectClue,
  onSelectVote,
  onGoToLive,
  onShowResults,
  gameComplete,
  earlyEndReason,
}) => {
  const isViewingClueHistory = selectedItem?.kind === 'clue';
  const isViewingVoteHistory = selectedItem?.kind === 'vote';

  const displayedClue = isViewingClueHistory
    ? allClues[selectedItem.index] ?? null
    : currentClue;

  const cluePlayer = displayedClue
    ? players.find((p) => p.id === displayedClue.player_id) ?? null
    : null;

  const displayedVote = isViewingVoteHistory
    ? allVotes[selectedItem.index] ?? null
    : currentVote;

  const votePlayer = displayedVote
    ? players.find((p) => p.id === displayedVote.player_id) ?? null
    : null;

  // Match the System 1 snapshot to the inspected clue when browsing history
  const activeSystem1: System1AnalysisEvent | null = isViewingClueHistory && displayedClue
    ? system1Analyses.find(
        (s) =>
          s.round === displayedClue.round &&
          s.player_id === displayedClue.player_id &&
          s.clue === displayedClue.clue
      ) ?? latestSystem1
    : latestSystem1;

  const eliminatedSet = new Set(allEliminations.map((e) => e.eliminated_player));
  const timelineScrollRef = useRef<HTMLDivElement>(null);

  // Decide which spotlight panel to render (history selections always take priority)
  const renderSpotlight = () => {
    if (isViewingClueHistory && displayedClue && cluePlayer) {
      return renderCluePerformance(displayedClue, cluePlayer);
    }

    if (isViewingVoteHistory && displayedVote && votePlayer) {
      return renderVotePerformance(displayedVote, votePlayer);
    }

    if (gameComplete && !isViewingHistory) {
      return (
        <div className="waiting-state">
          <div className="waiting-icon celebration">🏆</div>
          <div className="waiting-title">Game Complete!</div>
          <div className="waiting-context">
            <div className="context-item">
              <span className="context-label">Category:</span>
              <span className="context-value">{category}</span>
            </div>
            <div className="context-item">
              <span className="context-label">Secret Word:</span>
              <span className="context-value secret">{word}</span>
            </div>
            <div className="context-item">
              <span className="context-label">Rounds Played:</span>
              <span className="context-value">{currentRound}</span>
            </div>
          </div>
          {earlyEndReason && <div className="waiting-subtitle">{earlyEndReason}</div>}
          <div className="waiting-subtitle">
            Click any clue or vote in the timeline to inspect history, or open the full reveal.
          </div>
          <button className="stage-results-btn" onClick={onShowResults}>
            🏆 Reveal Imposters &amp; Showdown
          </button>
        </div>
      );
    }

    if (isDiscussionPhase && !isViewingHistory) {
      return (
        <div className="waiting-state">
          <div className="waiting-icon pulse">💬</div>
          <div className="waiting-title">Post-Game Table Talk</div>
          {thinkingPlayer && thinkingPlayer.action === 'discussion' ? (
            <div className="thinking-player-spotlight">
              <div className="thinking-player-info">
                <span className="thinking-player-name">{thinkingPlayer.playerId}</span>
                <span className="thinking-player-model">({thinkingPlayer.model})</span>
              </div>
              <div className="thinking-progress">
                reacting to the reveal... ({thinkingPlayer.index} of {thinkingPlayer.total})
              </div>
            </div>
          ) : (
            <div className="waiting-subtitle">Players are reacting to the reveal...</div>
          )}
        </div>
      );
    }

    if (isVotingPhase && displayedVote && votePlayer) {
      return renderVotePerformance(displayedVote, votePlayer);
    }

    if (isVotingPhase && !displayedVote) {
      return (
        <div className="waiting-state">
          <div className="waiting-icon pulse">🗳️</div>
          <div className="waiting-title">Voting Phase</div>
          {thinkingPlayer && thinkingPlayer.action === 'vote' ? (
            <div className="thinking-player-spotlight">
              <div className="thinking-player-info">
                <span className="thinking-player-name">{thinkingPlayer.playerId}</span>
                <span className="thinking-player-model">({thinkingPlayer.model})</span>
              </div>
              <div className="thinking-progress">
                is deliberating... ({thinkingPlayer.index} of {thinkingPlayer.total})
              </div>
              <div className="thinking-bar">
                <div
                  className="thinking-bar-fill"
                  style={{ width: `${(thinkingPlayer.index / thinkingPlayer.total) * 100}%` }}
                />
              </div>
            </div>
          ) : (
            <div className="waiting-subtitle">
              AI agents are analyzing clues and deciding who to eliminate...
            </div>
          )}
          <div className="thinking-dots">
            <span>.</span><span>.</span><span>.</span>
          </div>
        </div>
      );
    }

    if (displayedClue && cluePlayer) {
      return renderCluePerformance(displayedClue, cluePlayer);
    }

    if (currentRound === 0) {
      return (
        <div className="waiting-state">
          <div className="waiting-icon pulse">🎭</div>
          <div className="waiting-title">Game Starting...</div>
          <div className="waiting-context">
            <div className="context-item">
              <span className="context-label">Category:</span>
              <span className="context-value">{category}</span>
            </div>
            <div className="context-item">
              <span className="context-label">Secret Word:</span>
              <span className="context-value secret">{word}</span>
            </div>
            <div className="context-item">
              <span className="context-label">Players:</span>
              <span className="context-value">{players.length > 0 ? players.length : '...'}</span>
            </div>
          </div>
          <div className="waiting-subtitle">Assigning roles to AI agents...</div>
        </div>
      );
    }

    return (
      <div className="waiting-state">
        <div className="waiting-icon pulse">💭</div>
        <div className="waiting-title">Round {currentRound}</div>
        {thinkingPlayer && thinkingPlayer.action === 'clue' ? (
          <div className="thinking-player-spotlight">
            <div className="thinking-player-info">
              <span className="thinking-player-name">{thinkingPlayer.playerId}</span>
              <span className="thinking-player-model">({thinkingPlayer.model})</span>
            </div>
            <div className="thinking-progress">
              is crafting a clue... ({thinkingPlayer.index} of {thinkingPlayer.total})
            </div>
            <div className="thinking-bar">
              <div
                className="thinking-bar-fill"
                style={{ width: `${(thinkingPlayer.index / thinkingPlayer.total) * 100}%` }}
              />
            </div>
          </div>
        ) : (
          <div className="waiting-subtitle">AI agents are thinking of clues...</div>
        )}
        <div className="thinking-dots">
          <span>.</span><span>.</span><span>.</span>
        </div>
      </div>
    );
  };

  const renderVotePerformance = (vote: VoteEvent, player: Player) => (
    <div className="player-performance voting">
      <div className="performance-header">
        <div className="player-badge">
          <div className="player-avatar-large voting">{formatPlayerNumber(player.id)}</div>
          <div className="player-details">
            <div className="player-name">{player.id}</div>
            <div className="player-model">{vote.player_model || player.model}</div>
            <div className="round-indicator voting">
              🗳️ Voting Round {vote.voting_round} of {totalVotingRounds}
              {vote.latency_ms ? ` · ${(vote.latency_ms / 1000).toFixed(1)}s` : ''}
            </div>
          </div>
        </div>

        <div className="confidence-display">
          <div className="confidence-label">{vote.confidence}% confident</div>
          <div className="confidence-bar">
            <div className="confidence-fill voting" style={{ width: `${vote.confidence}%` }} />
          </div>
        </div>
      </div>

      <div className="vote-spotlight">
        <div className="vote-label">Voting to eliminate:</div>
        <div className="vote-target">
          <span className="target-name">{vote.vote}</span>
        </div>
        <div className="vote-reasoning">{vote.reasoning}</div>
      </div>

      {vote.votes_so_far && Object.keys(vote.votes_so_far).length > 0 && (
        <div className="vote-tally">
          <div className="tally-label">
            Current Vote Tally ({vote.total_votes_cast || '?'} of {vote.total_active_players || '?'} votes):
          </div>
          <div className="tally-list">
            {Object.entries(vote.votes_so_far)
              .sort(([, a], [, b]) => b - a)
              .map(([playerId, count]) => (
                <div key={playerId} className="tally-item">
                  <span className="tally-player">{playerId}</span>
                  <span className="tally-count">
                    {count} vote{count !== 1 ? 's' : ''}
                  </span>
                </div>
              ))}
          </div>
        </div>
      )}

      <div className="thinking-display voting">
        <div className="thinking-label">🗳️ Deliberation (System 2):</div>
        <div className="thinking-text">{vote.thinking}</div>
      </div>
    </div>
  );

  const renderCluePerformance = (clue: ClueEvent, player: Player) => (
    <div className={`player-performance ${clue.role}`}>
      <div className="performance-header">
        <div className="player-badge">
          <div className="player-avatar-large">{formatPlayerNumber(player.id)}</div>
          <div className="player-details">
            <div className="player-name">{player.id}</div>
            <div className="player-model">{clue.player_model || player.model}</div>
            <div className="round-indicator">
              Round {clue.round}
              {clue.latency_ms ? ` · ${(clue.latency_ms / 1000).toFixed(1)}s` : ''}
            </div>
          </div>
        </div>

        {clue.role === 'imposter' && (
          <div className="role-badge imposter">
            <span className="badge-icon">🎭</span>
            <span className="badge-text">Imposter</span>
            {clue.word_hypothesis && (
              <span className="guess-text">Guessing: {clue.word_hypothesis}</span>
            )}
          </div>
        )}

        <div className="confidence-display">
          <div className="confidence-label">{clue.confidence}% confident</div>
          <div className="confidence-bar">
            <div className="confidence-fill" style={{ width: `${clue.confidence}%` }} />
          </div>
        </div>
      </div>

      <div className="clue-spotlight">
        <div className="clue-label">Their Clue:</div>
        <div className="clue-word-massive">&ldquo;{clue.clue}&rdquo;</div>
      </div>

      <div className="thinking-display">
        <div className="thinking-label">💭 Inner Monologue (System 2):</div>
        <div className="thinking-text">{clue.thinking}</div>
      </div>
    </div>
  );

  const sortedSuspicions = activeSystem1
    ? Object.entries(activeSystem1.suspicion_scores).sort(([, a], [, b]) => b - a)
    : [];

  return (
    <div className="theater-stage">
      {/* Main spotlight + live System 1 Radar */}
      <div className={`spotlight-area ${isViewingHistory ? 'viewing-history' : ''}`}>
        {isViewingHistory && selectedItem && (
          <div className="history-indicator">
            <span className="history-badge">⏮ Viewing History</span>
            <span className="history-position">
              {selectedItem.kind === 'vote'
                ? `Vote ${selectedItem.index + 1} / ${allVotes.length}`
                : `Clue ${selectedItem.index + 1} / ${allClues.length}`}
            </span>
            <button className="return-to-live-btn" onClick={onGoToLive}>
              Return to Live →
            </button>
          </div>
        )}

        {renderSpotlight()}

        {/* Post-Game Popcorn Discussion */}
        {discussions.length > 0 && (
          <div className="discussion-panel">
            <div className="discussion-header">
              <span>💬 Post-Game Table Talk</span>
              <span className="discussion-count">{discussions.length} reactions</span>
            </div>
            <div className="discussion-feed">
              {discussions.map((d, idx) => (
                <div key={`${d.player_id}-${idx}`} className={`discussion-bubble ${d.role}`}>
                  <div className="discussion-meta">
                    <span className="discussion-author">
                      {d.role === 'imposter' ? '🎭' : '✓'} {d.player_id}
                    </span>
                    <span className="discussion-model">{d.player_model}</span>
                    <span className={`tone-badge tone-${d.tone}`}>{d.tone}</span>
                    {d.was_eliminated && <span className="elim-tag">Eliminated</span>}
                  </div>
                  <div className="discussion-text">&ldquo;{d.message}&rdquo;</div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Nano Banana 3 Visual Storytelling ("The Imposter's Mind's Eye") */}
        {visualArtifacts.length > 0 && (
          <div className="nano-banana-gallery">
            <div className="nb-header">
              <span className="nb-badge">🎨 NANO BANANA 3</span>
              <span className="nb-title">The Imposter&apos;s Mind&apos;s Eye</span>
              <span className="nb-sub">
                Painted from clues alone (never sees the secret word)
              </span>
            </div>
            <div className="nb-grid">
              {visualArtifacts
                .filter((a) => a.kind === 'minds_eye')
                .map((art) => (
                  <figure key={art.filename} className="nb-card">
                    <img
                      src={`${API_BASE_URL}${art.image_url}`}
                      alt={art.caption}
                      loading="lazy"
                    />
                    <figcaption>
                      <div className="nb-caption">{art.caption}</div>
                      <div className="nb-meta">
                        {art.model} · {(art.latency_ms / 1000).toFixed(1)}s
                      </div>
                    </figcaption>
                  </figure>
                ))}
            </div>
          </div>
        )}

        {/* System 1 Live Suspicion Radar powered by Google Gemini Decisions API */}
        {activeSystem1 ? (
          <div className="system1-radar">
            <div className="system1-radar-header">
              <div className="system1-title-group">
                <span className="system1-badge">⚡ SYSTEM 1</span>
                <span className="system1-model-name">{activeSystem1.model}</span>
                <span className="system1-subtitle">Live Suspicion Radar &amp; Clue Referee</span>
              </div>
              <div className="system1-telemetry">
                <span className="telemetry-pill">{activeSystem1.latency_ms} ms</span>
                <span className="telemetry-pill accent">
                  {activeSystem1.output_tokens} output tokens
                </span>
                <span className="telemetry-pill">
                  {activeSystem1.questions_evaluated} parallel checks
                </span>
              </div>
            </div>

            <div className="system1-referee-row">
              <div className="referee-metric">
                <span className="referee-label">Latest Clue (&ldquo;{activeSystem1.clue}&rdquo;):</span>
                <span className="referee-value">
                  {activeSystem1.clue_quality_label} ({activeSystem1.clue_quality_score.toFixed(1)}/{activeSystem1.clue_quality_max})
                </span>
              </div>
              <div className="referee-metric">
                <span className="referee-label">Giveaway Risk:</span>
                <span className={`referee-value ${activeSystem1.is_giveaway ? 'danger' : ''}`}>
                  {Math.round(activeSystem1.giveaway_probability * 100)}%
                </span>
              </div>
            </div>

            {sortedSuspicions.length > 0 && (
              <div className="suspicion-bars">
                {sortedSuspicions.map(([pid, prob]) => {
                  const pct = Math.round(prob * 100);
                  const isTop = pid === activeSystem1.top_suspect;
                  return (
                    <div key={pid} className={`suspicion-row ${isTop ? 'top-suspect' : ''}`}>
                      <span className="suspicion-player">
                        {pid}
                        {isTop && <span className="top-tag">TOP</span>}
                      </span>
                      <div className="suspicion-track">
                        <div
                          className={`suspicion-fill ${pct >= 65 ? 'high' : pct >= 40 ? 'medium' : 'low'}`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                      <span className="suspicion-pct">{pct}%</span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        ) : (
          !system1Enabled &&
          allClues.length > 0 && (
            <div className="system1-radar disabled-note">
              <span className="system1-badge">⚡ SYSTEM 1</span>
              <span>
                Configure <code>GEMINI_API_KEY</code> on the backend to enable live zero-output-token
                suspicion probabilities via Google&apos;s <code>gemini-decision-1</code> API.
              </span>
            </div>
          )
        )}
      </div>

      {/* Timeline sidebar */}
      <div className="timeline-sidebar">
        <div className="timeline-header">
          <h3>📜 Game History</h3>
          <div className="round-progress">
            Round {currentRound} / {totalRounds}
          </div>
        </div>

        <div className="timeline-scroll" ref={timelineScrollRef}>
          {(allVotes.length > 0 || allEliminations.length > 0) &&
            (() => {
              const votesByRound: Record<number, { vote: VoteEvent; originalIndex: number }[]> = {};
              allVotes.forEach((vote, index) => {
                if (!votesByRound[vote.voting_round]) {
                  votesByRound[vote.voting_round] = [];
                }
                votesByRound[vote.voting_round].push({ vote, originalIndex: index });
              });

              const votingRounds = Object.keys(votesByRound)
                .map(Number)
                .sort((a, b) => b - a);

              return votingRounds.map((votingRound) => {
                const elimination = allEliminations.find((e) => e.voting_round === votingRound);
                return (
                  <div key={`voting-round-${votingRound}`} className="timeline-round-block voting-block">
                    <div className="timeline-round-header current-round voting">
                      <span className="round-line" />
                      <span className="round-label">🗳️ Voting Round {votingRound}</span>
                      <span className="round-line" />
                    </div>

                    {elimination && (
                      <div
                        className={`timeline-item elimination ${
                          elimination.was_imposter ? 'caught' : 'innocent'
                        }`}
                      >
                        <div className="timeline-marker">
                          {elimination.was_imposter ? '🎭' : '❌'}
                        </div>
                        <div className="timeline-content">
                          <div className="timeline-meta">
                            <span className="timeline-player">{elimination.eliminated_player}</span>
                            <span
                              className={`elimination-badge ${
                                elimination.was_imposter ? 'imposter' : 'innocent'
                              }`}
                            >
                              {elimination.was_imposter ? 'IMPOSTER!' : 'Innocent'}
                            </span>
                          </div>
                          <div className="timeline-clue">
                            Eliminated with {elimination.vote_counts[elimination.eliminated_player]} votes
                          </div>
                          {elimination.remaining_imposters > 0 && (
                            <div className="remaining-imposters">
                              {elimination.remaining_imposters} imposter
                              {elimination.remaining_imposters !== 1 ? 's' : ''} remain
                            </div>
                          )}
                        </div>
                      </div>
                    )}

                    {votesByRound[votingRound].map(({ vote, originalIndex }) => {
                      const isSelected =
                        selectedItem?.kind === 'vote' && selectedItem.index === originalIndex;
                      const isLatest =
                        votingRound === currentVotingRound &&
                        originalIndex === allVotes.length - 1 &&
                        !isViewingHistory &&
                        !elimination;
                      return (
                        <div
                          key={`vote-${votingRound}-${originalIndex}`}
                          className={`timeline-item voting ${isLatest ? 'current' : ''} ${
                            isSelected ? 'selected' : ''
                          }`}
                          onClick={() => onSelectVote(originalIndex)}
                          role="button"
                          tabIndex={0}
                          onKeyDown={(e) => e.key === 'Enter' && onSelectVote(originalIndex)}
                        >
                          <div className="timeline-marker">{isSelected ? '👁' : '🗳️'}</div>
                          <div className="timeline-content">
                            <div className="timeline-meta">
                              <span className="timeline-player">{vote.player_id}</span>
                              <span className="timeline-round">→ {vote.vote}</span>
                            </div>
                            <div className="timeline-clue timeline-vote-reason">
                              {vote.reasoning}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                );
              });
            })()}

          {(() => {
            const cluesByRound: Record<number, { clue: ClueEvent; originalIndex: number }[]> = {};
            allClues.forEach((clue, index) => {
              if (!cluesByRound[clue.round]) {
                cluesByRound[clue.round] = [];
              }
              cluesByRound[clue.round].push({ clue, originalIndex: index });
            });

            const rounds = Object.keys(cluesByRound)
              .map(Number)
              .sort((a, b) => b - a);

            return rounds.map((round) => (
              <div key={round} className="timeline-round-block">
                <div
                  className={`timeline-round-header ${
                    round === currentRound ? 'current-round' : ''
                  }`}
                >
                  <span className="round-line" />
                  <span className="round-label">Round {round}</span>
                  <span className="round-line" />
                </div>

                {cluesByRound[round].map(({ clue, originalIndex }) => {
                  const isImposter = clue.role === 'imposter';
                  const isSelected =
                    selectedItem?.kind === 'clue' && selectedItem.index === originalIndex;
                  const isLatest =
                    originalIndex === allClues.length - 1 && !isViewingHistory && !isVotingPhase;

                  return (
                    <div
                      key={originalIndex}
                      className={`timeline-item ${isImposter ? 'imposter' : 'normal'} ${
                        isSelected ? 'selected' : ''
                      } ${isLatest ? 'current' : ''}`}
                      onClick={() => onSelectClue(originalIndex)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => e.key === 'Enter' && onSelectClue(originalIndex)}
                    >
                      <div className="timeline-marker">
                        {isSelected ? '👁' : isImposter ? '🎭' : '✓'}
                      </div>
                      <div className="timeline-content">
                        <div className="timeline-meta">
                          <span className="timeline-player">{clue.player_id}</span>
                          <span className="timeline-round">R{clue.round}</span>
                        </div>
                        <div className="timeline-clue">&ldquo;{clue.clue}&rdquo;</div>
                        {clue.role === 'imposter' && clue.word_hypothesis && (
                          <div className="timeline-guess">→ {clue.word_hypothesis}</div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            ));
          })()}
        </div>

        {/* Player gallery with live eliminated & thinking indicators */}
        <div className="player-gallery">
          <div className="gallery-label">Players</div>
          <div className="gallery-grid">
            {players.map((player) => {
              const isEliminated = eliminatedSet.has(player.id);
              const isThinking = thinkingPlayer?.playerId === player.id;
              const isActive =
                (!isVotingPhase && cluePlayer?.id === player.id) ||
                (isVotingPhase && votePlayer?.id === player.id);

              return (
                <div
                  key={player.id}
                  className={`player-chip ${isActive ? 'active' : ''} ${
                    isEliminated ? 'eliminated' : ''
                  } ${isThinking ? 'thinking' : ''}`}
                  title={`${player.id} (${player.model})${isEliminated ? ' - Eliminated' : ''}`}
                >
                  <div className="chip-avatar">
                    {isEliminated ? '✕' : formatPlayerNumber(player.id)}
                  </div>
                  <div className="chip-label">{player.id}</div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
};
