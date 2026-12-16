import type { ArchetypeId, LensMode, Player, SeatOverride } from '../types/game';

export interface TablePreset {
  id: string;
  name: string;
  tagline: string;
  badge: string;
  numPlayers: number;
  numImposters: number;
  numRounds: number;
  word: string;
  category: string;
  mysteryWord: boolean;
  defaultLens: LensMode;
  modelStrategy: 'mixed' | 'role-based' | 'single';
}

export interface GameSetupConfig {
  word: string;
  category: string;
  mystery_word: boolean;
  num_players: number;
  num_imposters: number;
  num_rounds: number;
  voting_rounds: number;
  model_strategy: 'mixed' | 'role-based' | 'single';
  enable_system1: boolean;
  enable_cross_exam: boolean;
  enable_discussion: boolean;
  enable_visuals: boolean;
  seat_overrides?: SeatOverride[];
  turnstile_token?: string;
  website_url?: string;
}

export const DEFAULT_ROSTER = [
  { name: 'Maya', initials: 'MY', accent: '#6d9dc5' },
  { name: 'Devon', initials: 'DV', accent: '#9683b8' },
  { name: 'Sora', initials: 'SR', accent: '#5fa88a' },
  { name: 'Marcus', initials: 'MC', accent: '#cf6a72' },
  { name: 'Priya', initials: 'PR', accent: '#cca05a' },
  { name: 'Leo', initials: 'LO', accent: '#7b93c9' },
  { name: 'Nadia', initials: 'ND', accent: '#c47b99' },
  { name: 'Tariq', initials: 'TQ', accent: '#5da6a6' },
  { name: 'Hannah', initials: 'HN', accent: '#a884bd' },
  { name: 'Cole', initials: 'CL', accent: '#c98259' },
  { name: 'Elena', initials: 'EL', accent: '#6fa7b8' },
  { name: 'Sam', initials: 'SM', accent: '#8ca868' },
];

export const ARCHETYPE_META: Record<ArchetypeId, { id: ArchetypeId; label: string; shortDesc: string }> = {
  sharp: {
    id: 'sharp',
    label: 'Sharp',
    shortDesc: 'Calibrated clues, spots subtle hedging, bluffs calmly.',
  },
  casual: {
    id: 'casual',
    label: 'Casual',
    shortDesc: 'Plays intuitively on first instincts and table vibe.',
  },
  wildcard: {
    id: 'wildcard',
    label: 'Wildcard',
    shortDesc: 'Lateral clues and bold accusations that shake up the room.',
  },
  rookie: {
    id: 'rookie',
    label: 'Rookie',
    shortDesc: 'Leans slightly literal and can sound eager under pressure.',
  },
};

export const WORD_PRESETS = [
  { label: 'Piano', word: 'piano', category: 'music' },
  { label: 'Campfire', word: 'campfire', category: 'outdoors' },
  { label: 'Beach', word: 'beach', category: 'nature' },
  { label: 'Pizza', word: 'pizza', category: 'food' },
  { label: 'Astronaut', word: 'astronaut', category: 'space' },
  { label: 'Chess', word: 'chess', category: 'games' },
];

export const TABLE_PRESETS: TablePreset[] = [
  {
    id: 'detective',
    name: 'Play Detective',
    tagline: 'Secret word stays hidden. Guess who is faking it before the reveal.',
    badge: 'Best for playing',
    numPlayers: 6,
    numImposters: 1,
    numRounds: 2,
    word: '',
    category: '',
    mysteryWord: true,
    defaultLens: 'play',
    modelStrategy: 'mixed',
  },
  {
    id: 'quick',
    name: 'Quick Match',
    tagline: '5 sharp players, tight 2-round deduction with X-Ray view on.',
    badge: 'Balanced 5p',
    numPlayers: 5,
    numImposters: 1,
    numRounds: 2,
    word: 'piano',
    category: 'music',
    mysteryWord: false,
    defaultLens: 'xray',
    modelStrategy: 'mixed',
  },
  {
    id: 'party',
    name: 'Party Table',
    tagline: '8 players with mixed habits: sharp readers, casuals, a wildcard, and a rookie.',
    badge: 'Mixed skill 8p',
    numPlayers: 8,
    numImposters: 2,
    numRounds: 2,
    word: 'campfire',
    category: 'outdoors',
    mysteryWord: false,
    defaultLens: 'xray',
    modelStrategy: 'mixed',
  },
  {
    id: 'showdown',
    name: 'Model Showdown',
    tagline: '6 frontier AI models face off with full Under the Hood telemetry.',
    badge: 'Tech view',
    numPlayers: 6,
    numImposters: 1,
    numRounds: 2,
    word: 'astronaut',
    category: 'space',
    mysteryWord: false,
    defaultLens: 'hood',
    modelStrategy: 'mixed',
  },
];

/**
 * Mirrors backend roster.get_default_archetypes():
 * - 4-5 players: all sharp (zero skill disparity)
 * - 6-7 players: subtle mix (sharp + casual)
 * - 8-12 players: full party-table spread
 */
export function getSkillDistribution(playerCount: number): {
  tierLabel: string;
  explanation: string;
  archetypes: ArchetypeId[];
} {
  if (playerCount <= 5) {
    return {
      tierLabel: 'Balanced Table (No Skill Spread)',
      explanation: 'At 4–5 seats every player runs Sharp so one loose clue does not end the round early.',
      archetypes: Array.from({ length: playerCount }, () => 'sharp'),
    };
  }
  if (playerCount <= 7) {
    const pool: ArchetypeId[] = ['sharp', 'casual', 'sharp', 'sharp', 'casual', 'sharp', 'sharp'];
    return {
      tierLabel: 'Subtle Table Mix',
      explanation: 'At 6–7 seats a couple of Casual players add natural human variance without tilting the room.',
      archetypes: pool.slice(0, playerCount),
    };
  }
  const pool: ArchetypeId[] = [
    'sharp',
    'casual',
    'sharp',
    'wildcard',
    'casual',
    'rookie',
    'sharp',
    'casual',
    'wildcard',
    'sharp',
    'rookie',
    'casual',
  ];
  return {
    tierLabel: 'Full Party-Table Spread',
    explanation: 'At 8–12 seats the table mirrors a real party: Sharp readers, Casuals, a Wildcard, and a Rookie.',
    archetypes: Array.from({ length: playerCount }, (_, i) => pool[i % pool.length]),
  };
}

export function getPlayerDisplay(
  player: Player | undefined,
  fallbackId: string,
  index = 0,
): { name: string; initials: string; accent: string; archetype: ArchetypeId } {
  const numMatch = fallbackId.match(/(\d+)$/);
  const seatIdx = numMatch ? Math.max(0, Number(numMatch[1]) - 1) : index;
  const fallback = DEFAULT_ROSTER[seatIdx % DEFAULT_ROSTER.length];
  const name = player?.name || fallback.name;
  const initials = player?.initials || name.slice(0, 2).toUpperCase();
  const accent = player?.accent || fallback.accent;
  const archetype: ArchetypeId = player?.archetype || 'sharp';
  return { name, initials, accent, archetype };
}

export function formatModelLabel(
  modelKey: string,
  catalog?: Record<string, { name: string; provider: string; resolved_id?: string }>,
): string {
  if (catalog && catalog[modelKey]?.name) {
    return catalog[modelKey].name;
  }
  const map: Record<string, string> = {
    'gemini-3': 'Gemini 3.8 Flash',
    'gemini-2.5': 'Gemini 3 Flash',
    'gemini-2.0': 'Gemini 3.5 Flash Lite',
    'gpt4o-mini': 'GPT-6 Luna',
    gpt4o: 'GPT-6.2 Sol',
    'gpt-astra': 'GPT-6.3 Astra',
    haiku: 'Claude Haiku 5.5',
    sonnet: 'Claude Sonnet 5.5',
    grok: 'Grok 4.7',
    'grok-fast': 'Grok 4.20 Fast',
    'qwen-coder': 'GLM-5.2',
  };
  return map[modelKey] ?? modelKey;
}
