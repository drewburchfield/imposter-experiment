/**
 * Custom hook for SSE game streaming with speed-controlled playback.
 * Scopes buffered state to the active gameId so starting a new game
 * never leaks events or errors from a previous session.
 */

import { useState, useEffect, useRef, useCallback } from 'react';
import { API_BASE_URL } from '../config/api';
import type { GameEvent } from '../types/game';

export type ConnectionStatus = 'connecting' | 'connected' | 'disconnected' | 'error';

export interface UseGameStreamResult {
  events: GameEvent[];
  isPlaying: boolean;
  setIsPlaying: (playing: boolean) => void;
  speed: number;
  setSpeed: (speed: number) => void;
  togglePlay: () => void;
  isBuffering: boolean;
  connectionStatus: ConnectionStatus;
  connectionError: string | null;
}

interface StreamSessionState {
  gameId: string | null;
  eventQueue: GameEvent[];
  displayedEvents: GameEvent[];
  currentIndex: number;
  connectionStatus: ConnectionStatus;
  connectionError: string | null;
}

function createInitialState(gameId: string | null): StreamSessionState {
  return {
    gameId,
    eventQueue: [],
    displayedEvents: [],
    currentIndex: 0,
    connectionStatus: gameId ? 'connecting' : 'disconnected',
    connectionError: null,
  };
}

function isContentEvent(event: GameEvent): boolean {
  return (
    event.type === 'clue' ||
    event.type === 'cross_exam' ||
    event.type === 'vote' ||
    event.type === 'elimination' ||
    event.type === 'discussion'
  );
}

export function useGameStream(gameId: string | null): UseGameStreamResult {
  const [sessionState, setSessionState] = useState<StreamSessionState>(() =>
    createInitialState(gameId)
  );
  const [isPlaying, setIsPlaying] = useState(true);
  const [speed, setSpeed] = useState(1.0);

  // When gameId changes (including reset to null), read fresh empty state immediately
  const activeState =
    sessionState.gameId === gameId ? sessionState : createInitialState(gameId);

  const gameCompletedRef = useRef<boolean>(false);
  const lastContentDisplayTimeRef = useRef<number>(0);
  const playbackTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const hasStreamFinished =
    activeState.connectionStatus === 'error' ||
    activeState.connectionStatus === 'disconnected' ||
    activeState.eventQueue.some((e) => e.type === 'game_complete' || e.type === 'error');
  const isBuffering =
    isPlaying &&
    activeState.currentIndex >= activeState.eventQueue.length &&
    activeState.eventQueue.length > 0 &&
    !hasStreamFinished;

  // Connect to SSE stream for the current gameId
  useEffect(() => {
    gameCompletedRef.current = false;
    lastContentDisplayTimeRef.current = 0;

    if (!gameId) {
      return;
    }

    const eventSource = new EventSource(`${API_BASE_URL}/api/game/${gameId}/stream`);

    eventSource.onopen = () => {
      setSessionState((prev) => {
        const base = prev.gameId === gameId ? prev : createInitialState(gameId);
        return { ...base, connectionStatus: 'connected', connectionError: null };
      });
    };

    eventSource.onmessage = (event) => {
      try {
        if (!event.data) return;
        const parsed: unknown = JSON.parse(event.data);
        if (!parsed || typeof parsed !== 'object' || typeof (parsed as { type?: unknown }).type !== 'string') {
          throw new Error('Malformed event payload');
        }
        const gameEvent = parsed as GameEvent;

        if (gameEvent.type === 'error') {
          gameCompletedRef.current = true;
          eventSource.close();
        }
        if (gameEvent.type === 'game_complete') {
          gameCompletedRef.current = true;
        }

        setSessionState((prev) => {
          const base = prev.gameId === gameId ? prev : createInitialState(gameId);
          return {
            ...base,
            connectionStatus: gameEvent.type === 'error' ? 'error' : 'connected',
            connectionError:
              gameEvent.type === 'error' ? `Game error: ${gameEvent.message}` : null,
            eventQueue: [...base.eventQueue, gameEvent],
          };
        });
      } catch (parseError) {
        console.error('Failed to parse game event:', parseError);
        setSessionState((prev) => {
          const base = prev.gameId === gameId ? prev : createInitialState(gameId);
          return { ...base, connectionError: 'Received invalid data from server.' };
        });
      }
    };

    eventSource.onerror = () => {
      if (gameCompletedRef.current) {
        eventSource.close();
        setSessionState((prev) => {
          const base = prev.gameId === gameId ? prev : createInitialState(gameId);
          return { ...base, connectionStatus: 'disconnected' };
        });
        return;
      }

      // Close immediately so EventSource never auto-reconnects into a running/409 stream
      eventSource.close();
      setSessionState((prev) => {
        const base = prev.gameId === gameId ? prev : createInitialState(gameId);
        return {
          ...base,
          connectionStatus: 'error',
          connectionError: 'Connection to game server lost. Please start a new game.',
        };
      });
    };

    return () => {
      eventSource.close();
    };
  }, [gameId]);

  const nextQueuedEvent =
    activeState.currentIndex < activeState.eventQueue.length
      ? activeState.eventQueue[activeState.currentIndex]
      : null;

  // Speed-controlled playback loop (depends only on the next event, never the whole queue array)
  useEffect(() => {
    if (!gameId || !isPlaying || !nextQueuedEvent) {
      if (playbackTimerRef.current) {
        clearTimeout(playbackTimerRef.current);
        playbackTimerRef.current = null;
      }
      return;
    }

    const nextEvent = nextQueuedEvent;
    const now = Date.now();

    let delay: number;
    if (activeState.displayedEvents.length === 0) {
      delay = 0;
    } else if (nextEvent.type === 'clue') {
      delay = Math.max(0, lastContentDisplayTimeRef.current + 2600 / speed - now);
    } else if (nextEvent.type === 'cross_exam') {
      delay = Math.max(0, lastContentDisplayTimeRef.current + 3600 / speed - now);
    } else if (nextEvent.type === 'vote') {
      delay = Math.max(0, lastContentDisplayTimeRef.current + 2400 / speed - now);
    } else if (nextEvent.type === 'elimination') {
      delay = Math.max(0, lastContentDisplayTimeRef.current + 2600 / speed - now);
    } else if (nextEvent.type === 'discussion') {
      delay = Math.max(0, lastContentDisplayTimeRef.current + 2400 / speed - now);
    } else if (nextEvent.type === 'game_complete') {
      delay = Math.max(0, lastContentDisplayTimeRef.current + 1500 / speed - now);
    } else if (nextEvent.type === 'system1_analysis' || nextEvent.type === 'visual_artifact') {
      delay = 40;
    } else {
      delay = 50;
    }

    playbackTimerRef.current = setTimeout(() => {
      if (isContentEvent(nextEvent)) {
        lastContentDisplayTimeRef.current = Date.now();
      }
      setSessionState((prev) => {
        if (prev.gameId !== gameId) return prev;
        return {
          ...prev,
          displayedEvents: [...prev.displayedEvents, nextEvent],
          currentIndex: prev.currentIndex + 1,
        };
      });
    }, delay);

    return () => {
      if (playbackTimerRef.current) {
        clearTimeout(playbackTimerRef.current);
        playbackTimerRef.current = null;
      }
    };
  }, [
    gameId,
    isPlaying,
    activeState.currentIndex,
    nextQueuedEvent,
    activeState.displayedEvents.length,
    speed,
  ]);

  const togglePlay = useCallback(() => {
    setIsPlaying((prev) => !prev);
  }, []);

  return {
    events: activeState.displayedEvents,
    isPlaying,
    setIsPlaying,
    speed,
    setSpeed,
    togglePlay,
    isBuffering,
    connectionStatus: activeState.connectionStatus,
    connectionError: activeState.connectionError,
  };
}
