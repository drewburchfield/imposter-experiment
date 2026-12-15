/**
 * ImposterReveal - Post-game imposter revelation plus System 1 vs System 2 showdown.
 */

import React from 'react';
import type { System1Summary } from '../types/game';
import './ImposterReveal.css';

interface ImposterRevealProps {
  imposters: string[];
  eliminated: string[];
  players: Array<{ id: string; model: string }>;
  detectionAccuracy: number;
  word: string;
  system1Summary?: System1Summary | null;
}

export const ImposterReveal: React.FC<ImposterRevealProps> = ({
  imposters,
  eliminated,
  players,
  detectionAccuracy,
  word,
  system1Summary,
}) => {
  return (
    <div className="imposter-reveal-overlay">
      <div className="reveal-header">
        <h1 className="reveal-title">
          <span className="title-line">THE IMPOSTERS</span>
          <span className="title-line delay-1">WERE...</span>
        </h1>
        <div className="word-reveal delay-2">
          The word was: <span className="secret-word">{word}</span>
        </div>
      </div>

      <div className="imposter-cards">
        {imposters.map((imposterId, index) => {
          const player = players.find((p) => p.id === imposterId);
          const wasCaught = eliminated.includes(imposterId);

          return (
            <div
              key={imposterId}
              className={`imposter-card ${wasCaught ? 'caught' : 'escaped'}`}
              style={{ animationDelay: `${0.8 + index * 0.3}s` }}
            >
              <div className="card-glow" />
              <div className="card-inner">
                <div className="mask-container">
                  <div className="mask-icon">🎭</div>
                  <div className="mask-glow" />
                </div>

                <div className="player-info">
                  <div className="player-name">{imposterId}</div>
                  <div className="player-model">{player?.model || 'Unknown'}</div>
                </div>

                <div className={`status-badge ${wasCaught ? 'caught' : 'escaped'}`}>
                  {wasCaught ? (
                    <>
                      <span className="status-icon">✓</span>
                      <span className="status-text">CAUGHT</span>
                    </>
                  ) : (
                    <>
                      <span className="status-icon">→</span>
                      <span className="status-text">ESCAPED</span>
                    </>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>

      <div className="detection-score delay-3">
        <div className="score-label">System 2 Players Detection Rate</div>
        <div className="score-value">{(detectionAccuracy * 100).toFixed(0)}%</div>
        <div className="score-bar">
          <div className="score-fill" style={{ width: `${detectionAccuracy * 100}%` }} />
        </div>
      </div>

      {system1Summary && (
        <div className="system1-showdown delay-3">
          <div className="showdown-header">
            ⚡ System 1 ({system1Summary.model}) vs System 2 Players
          </div>
          <div className="showdown-grid">
            <div className="showdown-stat">
              <span className="stat-label">System 1 Accuracy</span>
              <span className="stat-value">
                {(system1Summary.detection_accuracy * 100).toFixed(0)}%
              </span>
              <span className="stat-sub">
                Top picks: {system1Summary.top_suspects.join(', ') || 'None'}
              </span>
            </div>
            <div className="showdown-stat">
              <span className="stat-label">Avg Latency</span>
              <span className="stat-value">{system1Summary.avg_latency_ms} ms</span>
              <span className="stat-sub">
                vs {(system1Summary.system2_avg_latency_ms / 1000).toFixed(1)}s System 2
                {system1Summary.speedup_factor ? ` (${system1Summary.speedup_factor}x faster)` : ''}
              </span>
            </div>
            <div className="showdown-stat">
              <span className="stat-label">Output Tokens</span>
              <span className="stat-value">{system1Summary.total_output_tokens}</span>
              <span className="stat-sub">
                {system1Summary.total_questions_evaluated} calibrated checks
              </span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
