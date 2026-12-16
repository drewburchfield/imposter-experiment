import { useEffect, useRef, useState } from 'react';
import {
  ARCHETYPE_META,
  DEFAULT_ROSTER,
  TABLE_PRESETS,
  WORD_PRESETS,
  formatModelLabel,
  getSkillDistribution,
  type GameSetupConfig,
  type TablePreset,
} from '../config/tablePresets';
import type { ArchetypeId, LensMode, SavedGameSummary, SeatOverride, ServerStatus } from '../types/game';
import './TableSetupLobby.css';

declare global {
  interface Window {
    turnstile?: {
      render: (
        container: HTMLElement,
        options: {
          sitekey: string;
          theme?: 'dark' | 'light' | 'auto';
          callback?: (token: string) => void;
          'expired-callback'?: () => void;
          'error-callback'?: () => void;
        },
      ) => string;
      reset: (widgetId?: string) => void;
      remove: (widgetId?: string) => void;
    };
  }
}

interface TableSetupLobbyProps {
  serverStatus: ServerStatus | null;
  savedGames: SavedGameSummary[];
  isStarting: boolean;
  errorMessage: string | null;
  onStartGame: (config: GameSetupConfig, initialLens: LensMode) => void;
  onReplayGame: (gameId: string) => void;
}

const DEFAULT_MODEL_KEYS = ['gemini-3', 'gpt4o-mini', 'haiku', 'grok', 'sonnet', 'qwen-coder'];

export function TableSetupLobby({
  serverStatus,
  savedGames,
  isStarting,
  errorMessage,
  onStartGame,
  onReplayGame,
}: TableSetupLobbyProps) {
  const [customizeOpen, setCustomizeOpen] = useState(false);
  const [detectiveSeats, setDetectiveSeats] = useState<5 | 6 | 8>(6);
  const [word, setWord] = useState('piano');
  const [category, setCategory] = useState('music');
  const [mysteryWord, setMysteryWord] = useState(false);
  const [numPlayers, setNumPlayers] = useState(6);
  const [numImposters, setNumImposters] = useState(1);
  const [numRounds, setNumRounds] = useState(2);
  const [defaultLens, setDefaultLens] = useState<LensMode>('play');
  const [enableSystem1, setEnableSystem1] = useState(true);
  const [enableCrossExam, setEnableCrossExam] = useState(true);
  const [enableDiscussion, setEnableDiscussion] = useState(true);
  const [enableVisuals, setEnableVisuals] = useState(true);

  const modelKeys = serverStatus?.available_models
    ? Object.keys(serverStatus.available_models)
    : DEFAULT_MODEL_KEYS;

  const [seatModels, setSeatModels] = useState<Record<number, string>>({});
  const [seatArchetypes, setSeatArchetypes] = useState<Record<number, ArchetypeId>>({});
  const [honeypot, setHoneypot] = useState('');
  const [turnstileToken, setTurnstileToken] = useState<string | null>(null);
  const turnstileContainerRef = useRef<HTMLDivElement | null>(null);
  const turnstileWidgetIdRef = useRef<string | null>(null);

  const turnstileSiteKey = serverStatus?.turnstile_site_key ?? null;
  const dailyBudgetExhausted = serverStatus?.daily_games_remaining === 0;

  useEffect(() => {
    if (!turnstileSiteKey) return;
    let cancelled = false;

    const mountWidget = () => {
      if (cancelled || !turnstileContainerRef.current || !window.turnstile) return;
      if (turnstileWidgetIdRef.current) {
        window.turnstile.remove(turnstileWidgetIdRef.current);
        turnstileWidgetIdRef.current = null;
      }
      turnstileWidgetIdRef.current = window.turnstile.render(turnstileContainerRef.current, {
        sitekey: turnstileSiteKey,
        theme: 'dark',
        callback: (token) => setTurnstileToken(token),
        'expired-callback': () => setTurnstileToken(null),
        'error-callback': () => setTurnstileToken(null),
      });
    };

    if (window.turnstile) {
      mountWidget();
    } else {
      const existing = document.querySelector<HTMLScriptElement>(
        'script[src^="https://challenges.cloudflare.com/turnstile/v0/api.js"]',
      );
      if (existing) {
        existing.addEventListener('load', mountWidget, { once: true });
      } else {
        const script = document.createElement('script');
        script.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
        script.async = true;
        script.defer = true;
        script.addEventListener('load', mountWidget, { once: true });
        document.head.appendChild(script);
      }
    }

    return () => {
      cancelled = true;
      if (turnstileWidgetIdRef.current && window.turnstile) {
        window.turnstile.remove(turnstileWidgetIdRef.current);
        turnstileWidgetIdRef.current = null;
      }
    };
  }, [turnstileSiteKey]);

  const distribution = getSkillDistribution(numPlayers);
  const maxImposters = Math.max(1, Math.min(4, numPlayers - 2));
  const safeImposters = Math.min(numImposters, maxImposters);

  const canStartLiveGame =
    !isStarting && !dailyBudgetExhausted && (!turnstileSiteKey || Boolean(turnstileToken));

  const submitGame = (config: GameSetupConfig, initialLens: LensMode) => {
    onStartGame(
      {
        ...config,
        turnstile_token: turnstileToken ?? undefined,
        website_url: honeypot || undefined,
      },
      initialLens,
    );
    if (turnstileWidgetIdRef.current && window.turnstile) {
      window.turnstile.reset(turnstileWidgetIdRef.current);
      setTurnstileToken(null);
    }
  };

  const startDetectiveRound = () => {
    const imposters = detectiveSeats >= 8 ? 2 : 1;
    submitGame(
      {
        word: '',
        category: '',
        mystery_word: true,
        num_players: detectiveSeats,
        num_imposters: imposters,
        num_rounds: 2,
        voting_rounds: imposters,
        model_strategy: 'mixed',
        enable_system1: true,
        enable_cross_exam: true,
        enable_discussion: true,
        enable_visuals: true,
      },
      'play',
    );
  };

  const launchPreset = (preset: TablePreset) => {
    submitGame(
      {
        word: preset.word,
        category: preset.category,
        mystery_word: preset.mysteryWord,
        num_players: preset.numPlayers,
        num_imposters: preset.numImposters,
        num_rounds: preset.numRounds,
        voting_rounds: preset.numImposters,
        model_strategy: preset.modelStrategy,
        enable_system1: true,
        enable_cross_exam: true,
        enable_discussion: true,
        enable_visuals: true,
      },
      preset.defaultLens,
    );
  };

  const loadPresetIntoCustomizer = (preset: TablePreset) => {
    setMysteryWord(preset.mysteryWord);
    if (!preset.mysteryWord) {
      setWord(preset.word);
      setCategory(preset.category);
    }
    setNumPlayers(preset.numPlayers);
    setNumImposters(preset.numImposters);
    setNumRounds(preset.numRounds);
    setDefaultLens(preset.defaultLens);
    setSeatArchetypes({});
    setCustomizeOpen(true);
  };

  const handleStartCustom = () => {
    const seatOverrides: SeatOverride[] = distribution.archetypes.map((defaultArch, idx) => {
      const override: SeatOverride = {
        archetype: seatArchetypes[idx] ?? defaultArch,
      };
      if (seatModels[idx]) {
        override.model = seatModels[idx];
      }
      return override;
    });

    submitGame(
      {
        word: mysteryWord ? '' : word.trim() || 'piano',
        category: mysteryWord ? '' : category.trim() || 'music',
        mystery_word: mysteryWord,
        num_players: numPlayers,
        num_imposters: safeImposters,
        num_rounds: numRounds,
        voting_rounds: safeImposters,
        model_strategy: 'mixed',
        enable_system1: enableSystem1,
        enable_cross_exam: enableCrossExam,
        enable_discussion: enableDiscussion,
        enable_visuals: enableVisuals,
        seat_overrides: seatOverrides,
      },
      mysteryWord ? 'play' : defaultLens,
    );
  };

  const spectatePresets = TABLE_PRESETS.filter((p) => p.id !== 'detective');

  return (
    <div className="lobby-shell">
      <nav className="lobby-nav">
        <div className="lobby-brand">
          <span className="lobby-mark" aria-hidden="true" />
          <span className="lobby-title">The Imposter Experiment</span>
        </div>
        <div className="lobby-nav-right">
          {serverStatus?.system1_enabled && (
            <span className="lobby-status-text">
              Instant Read <strong>on</strong>
            </span>
          )}
          {serverStatus?.visuals_enabled && (
            <span className="lobby-status-text">
              Imposter Sketch <strong>on</strong>
            </span>
          )}
          <a href="/simulator" className="lobby-sim-link">
            Probability Lab
          </a>
        </div>
      </nav>

      <main className="lobby-main">
        <section className="lobby-hero">
          <h1>Can AI players spot who is faking it?</h1>
          <p>
            Everyone at the table shares one secret word except the imposter. Play blind as a
            detective, switch on X-Ray to read each player’s thoughts, or inspect Under the Hood
            to compare slow reasoning models against an instant zero-token read.
          </p>
        </section>

        {errorMessage && <div className="lobby-error">{errorMessage}</div>}

        {dailyBudgetExhausted && (
          <div className="lobby-error">
            Today’s live game budget is full. Open any finished game under Recent Games below to
            replay it for free.
          </div>
        )}

        {/* Invisible honeypot trap for automated form-filling bots */}
        <div
          aria-hidden="true"
          style={{
            position: 'absolute',
            left: '-9999px',
            width: 1,
            height: 1,
            overflow: 'hidden',
            opacity: 0,
            pointerEvents: 'none',
          }}
        >
          <label htmlFor="website_url">Website</label>
          <input
            id="website_url"
            name="website_url"
            type="text"
            tabIndex={-1}
            autoComplete="off"
            value={honeypot}
            onChange={(e) => setHoneypot(e.target.value)}
          />
        </div>

        {turnstileSiteKey && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 6 }}>
            <div ref={turnstileContainerRef} />
            {!turnstileToken && (
              <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                Complete the quick check above to start a live AI game.
              </span>
            )}
          </div>
        )}

        {/* Asymmetric Primary Play + Secondary Mode List */}
        <section className="lobby-split">
          <div className="lobby-featured">
            <div>
              <div className="lobby-eyebrow">Play Along · Secret word hidden</div>
              <h2>Play Detective</h2>
              <p>
                The server picks a random word you never see. Watch the table trade clues, listen
                to the Hot Seat grilling, and lock in your suspect before the reveal to see if you
                beat Instant Read and the AI table.
              </p>
            </div>

            <div className="lobby-steps-row">
              <div>
                <div className="lobby-step-num">01</div>
                <div className="lobby-step-lbl">Two rounds of clues</div>
              </div>
              <div>
                <div className="lobby-step-num">02</div>
                <div className="lobby-step-lbl">Hot Seat questioning</div>
              </div>
              <div>
                <div className="lobby-step-num">03</div>
                <div className="lobby-step-lbl">Your pick vs AI</div>
              </div>
            </div>

            <div className="lobby-featured-footer">
              <div className="lobby-size-toggle" role="group" aria-label="Detective table size">
                {([5, 6, 8] as const).map((seats) => (
                  <button
                    key={seats}
                    type="button"
                    className={`lobby-size-btn ${detectiveSeats === seats ? 'active' : ''}`}
                    onClick={() => setDetectiveSeats(seats)}
                  >
                    {seats} seats
                  </button>
                ))}
              </div>
              <button
                type="button"
                disabled={!canStartLiveGame}
                className="lobby-btn-primary"
                onClick={startDetectiveRound}
              >
                {isStarting ? 'Dealing seats...' : 'Start Blind Round'}
              </button>
            </div>
          </div>

          <div className="lobby-modes">
            <div className="lobby-modes-header">
              <span>Watch & Inspect Modes</span>
              <span style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-muted)' }}>
                Spoilers visible
              </span>
            </div>

            {spectatePresets.map((preset) => (
              <div key={preset.id} className="lobby-mode-row">
                <div>
                  <div className="lobby-mode-name">{preset.name}</div>
                  <div className="lobby-mode-meta">{preset.tagline}</div>
                </div>
                <div className="lobby-mode-actions">
                  <button
                    type="button"
                    className="lobby-btn-ghost"
                    onClick={() => loadPresetIntoCustomizer(preset)}
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    disabled={!canStartLiveGame}
                    className="lobby-mode-play"
                    onClick={() => launchPreset(preset)}
                  >
                    Start
                  </button>
                </div>
              </div>
            ))}

            <div className="lobby-mode-row" style={{ background: 'rgba(255, 255, 255, 0.015)' }}>
              <div>
                <div className="lobby-mode-name">Custom Table</div>
                <div className="lobby-mode-meta">
                  Choose any secret word, 4–12 seats, models, and skill habits.
                </div>
              </div>
              <button
                type="button"
                className="lobby-btn-ghost"
                onClick={() => setCustomizeOpen((prev) => !prev)}
              >
                {customizeOpen ? 'Close' : 'Customize'}
              </button>
            </div>
          </div>
        </section>

        {/* Customize Table Drawer */}
        {customizeOpen && (
          <section className="lobby-panel">
            <div className="lobby-panel-header">
              <div>
                <h2 className="lobby-panel-title">Customize Table</h2>
                <p className="lobby-panel-sub">
                  Skill spread activates as seat count rises; override any seat below.
                </p>
              </div>
              <button
                type="button"
                className="lobby-btn-ghost"
                onClick={() => setCustomizeOpen(false)}
              >
                Hide
              </button>
            </div>

            <div className="lobby-custom-body">
              <div className="lobby-field-group">
                <div>
                  <div className="lobby-label">
                    <span>Secret Word & Category</span>
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer', color: 'var(--accent-brass)' }}>
                      <input
                        type="checkbox"
                        checked={mysteryWord}
                        onChange={(e) => setMysteryWord(e.target.checked)}
                        style={{ accentColor: '#d49a47' }}
                      />
                      Surprise Me (hide word)
                    </label>
                  </div>
                  {mysteryWord ? (
                    <div className="lobby-tier-box" style={{ borderLeftColor: 'var(--accent-brass)' }}>
                      <div className="lobby-tier-title">Blind Detective Mode</div>
                      <div className="lobby-tier-desc">
                        The server picks a random word and starts in Play Along so you can guess.
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className="lobby-two-col">
                        <input
                          className="lobby-input"
                          value={word}
                          onChange={(e) => setWord(e.target.value)}
                          placeholder="Secret word (e.g. piano)"
                        />
                        <input
                          className="lobby-input"
                          value={category}
                          onChange={(e) => setCategory(e.target.value)}
                          placeholder="Category (e.g. music)"
                        />
                      </div>
                      <div className="lobby-word-chips">
                        {WORD_PRESETS.map((wp) => (
                          <button
                            key={wp.word}
                            type="button"
                            className={`lobby-chip ${word === wp.word ? 'active' : ''}`}
                            onClick={() => {
                              setWord(wp.word);
                              setCategory(wp.category);
                            }}
                          >
                            {wp.label}
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                </div>

                <div>
                  <div className="lobby-label">
                    <span>Table Size</span>
                    <strong style={{ color: 'var(--text-primary)' }}>{numPlayers} Players</strong>
                  </div>
                  <input
                    type="range"
                    min={4}
                    max={12}
                    value={numPlayers}
                    onChange={(e) => {
                      const nextCount = Number(e.target.value);
                      setNumPlayers(nextCount);
                      setNumImposters((prev) => Math.min(prev, Math.max(1, nextCount - 2)));
                      setSeatArchetypes({});
                    }}
                    style={{ width: '100%', accentColor: '#d49a47' }}
                  />
                  <div className="lobby-tier-box" style={{ marginTop: 8 }}>
                    <div className="lobby-tier-title">{distribution.tierLabel}</div>
                    <div className="lobby-tier-desc">{distribution.explanation}</div>
                  </div>
                </div>

                <div className="lobby-two-col">
                  <div>
                    <div className="lobby-label">
                      <span>Imposters</span>
                    </div>
                    <select
                      className="lobby-select"
                      value={safeImposters}
                      onChange={(e) => setNumImposters(Number(e.target.value))}
                    >
                      {Array.from({ length: maxImposters }, (_, i) => i + 1).map((n) => (
                        <option key={n} value={n}>
                          {n} {n === 1 ? 'Imposter' : 'Imposters'}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <div className="lobby-label">
                      <span>Clue Rounds</span>
                    </div>
                    <select
                      className="lobby-select"
                      value={numRounds}
                      onChange={(e) => setNumRounds(Number(e.target.value))}
                    >
                      {[1, 2, 3, 4].map((r) => (
                        <option key={r} value={r}>
                          {r} {r === 1 ? 'Round' : 'Rounds'}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div>
                  <div className="lobby-label">
                    <span>Starting Lens</span>
                  </div>
                  <div className="lobby-word-chips" style={{ marginTop: 0 }}>
                    {(
                      [
                        { id: 'play', label: 'Play Along' },
                        { id: 'xray', label: 'X-Ray' },
                        { id: 'hood', label: 'Under the Hood' },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        className={`lobby-chip ${defaultLens === opt.id ? 'active' : ''}`}
                        onClick={() => setDefaultLens(opt.id)}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="lobby-toggles">
                  <label className="lobby-toggle">
                    <input
                      type="checkbox"
                      checked={enableCrossExam}
                      onChange={(e) => setEnableCrossExam(e.target.checked)}
                    />
                    Hot Seat (Pre-Vote Grill)
                  </label>
                  <label className="lobby-toggle">
                    <input
                      type="checkbox"
                      checked={enableSystem1}
                      onChange={(e) => setEnableSystem1(e.target.checked)}
                    />
                    Instant Read (System 1)
                  </label>
                  <label className="lobby-toggle">
                    <input
                      type="checkbox"
                      checked={enableVisuals}
                      onChange={(e) => setEnableVisuals(e.target.checked)}
                    />
                    Imposter Sketch
                  </label>
                  <label className="lobby-toggle">
                    <input
                      type="checkbox"
                      checked={enableDiscussion}
                      onChange={(e) => setEnableDiscussion(e.target.checked)}
                    />
                    Post-Game Table Talk
                  </label>
                </div>

                <button
                  type="button"
                  disabled={!canStartLiveGame}
                  className="lobby-btn-primary"
                  style={{ padding: '11px 16px' }}
                  onClick={handleStartCustom}
                >
                  {isStarting ? 'Dealing seats...' : `Start ${numPlayers}-Player Game`}
                </button>
              </div>

              <div>
                <div className="lobby-label">
                  <span>Seat Lineup</span>
                  <span style={{ color: 'var(--text-muted)', fontWeight: 400 }}>Optional per-seat overrides</span>
                </div>
                <div className="lobby-seats-grid">
                  {distribution.archetypes.map((defaultArch, idx) => {
                    const seat = DEFAULT_ROSTER[idx % DEFAULT_ROSTER.length];
                    const chosenArch = seatArchetypes[idx] ?? defaultArch;
                    return (
                      <div key={`${seat.name}-${idx}`} className="lobby-seat-row">
                        <span className="lobby-seat-avatar" style={{ background: seat.accent }}>
                          {seat.initials}
                        </span>
                        <strong style={{ color: 'var(--text-primary)' }}>{seat.name}</strong>
                        <select
                          className="lobby-select"
                          style={{ padding: '5px 8px', fontSize: 12 }}
                          value={seatModels[idx] ?? ''}
                          onChange={(e) =>
                            setSeatModels((prev) => ({ ...prev, [idx]: e.target.value }))
                          }
                        >
                          <option value="">Auto-mix model</option>
                          {modelKeys.map((key) => (
                            <option key={key} value={key}>
                              {formatModelLabel(key, serverStatus?.available_models)}
                            </option>
                          ))}
                        </select>
                        <select
                          className="lobby-select"
                          style={{ padding: '5px 8px', fontSize: 12 }}
                          value={chosenArch}
                          onChange={(e) =>
                            setSeatArchetypes((prev) => ({
                              ...prev,
                              [idx]: e.target.value as ArchetypeId,
                            }))
                          }
                        >
                          {Object.values(ARCHETYPE_META).map((arch) => (
                            <option key={arch.id} value={arch.id}>
                              {arch.label}
                            </option>
                          ))}
                        </select>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          </section>
        )}

        {/* Recent Persisted Games */}
        {savedGames.length > 0 && (
          <section className="lobby-panel">
            <div className="lobby-panel-header">
              <div>
                <h2 className="lobby-panel-title">Recent Games</h2>
                <p className="lobby-panel-sub">Replay any completed game with full thoughts and Instant Read.</p>
              </div>
            </div>
            <div className="lobby-history-rows">
              {savedGames.slice(0, 6).map((game) => {
                const winner = game.result?.winner;
                return (
                  <button
                    key={game.id}
                    type="button"
                    className="lobby-history-row"
                    onClick={() => onReplayGame(game.id)}
                  >
                    <strong style={{ fontFamily: 'var(--font-display)', fontSize: 14.5, color: 'var(--text-primary)' }}>
                      {game.word}
                    </strong>
                    <span className="lobby-hide-sm" style={{ color: 'var(--text-secondary)' }}>
                      {game.category}
                    </span>
                    <span style={{ color: 'var(--text-secondary)' }}>
                      {game.num_players} seats · {game.num_imposters} imposter{game.num_imposters > 1 ? 's' : ''}
                    </span>
                    <span
                      className="lobby-hide-sm"
                      style={{
                        fontFamily: 'var(--font-mono)',
                        fontSize: 11.5,
                        color: winner === 'civilians' ? 'var(--accent-sage)' : 'var(--accent-crimson)',
                      }}
                    >
                      {winner === 'civilians' ? 'Table won' : winner === 'imposters' ? 'Imposter won' : 'Saved'}
                    </span>
                    <span style={{ textAlign: 'right', fontSize: 12, color: 'var(--text-secondary)' }}>
                      Replay
                    </span>
                  </button>
                );
              })}
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
