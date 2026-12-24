import { useCallback, useEffect, useRef, useState } from "react";

import {
  ApiError,
  apiClient,
  buildWsUrl,
  getStoredToken,
  setStoredToken,
  type EngineEvent,
  type EngineStatusPayload,
  type WsFrameData,
  type WsServerMessage,
} from "../api/client";

export type ConnectionState = "connecting" | "open" | "closed" | "auth_error";

const MAX_EVENTS = 500;
const RECONNECT_DELAYS_MS = [800, 1500, 3000, 5000];
const PING_INTERVAL_MS = 25000;

function eventKey(ev: EngineEvent): string {
  return `${ev.timestamp}|${ev.level}|${ev.category}|${ev.message}`;
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export interface EngineStreamState {
  connectionState: ConnectionState;
  status: EngineStatusPayload | null;
  events: EngineEvent[];
  latestFrame: WsFrameData | null;
  lastError: string | null;
  authRequired: boolean;
  token: string;
  applyToken: (nextToken: string) => void;
  reconnect: () => void;
  refreshStatus: () => Promise<void>;
  refreshEvents: () => Promise<void>;
  clearEvents: () => void;
  setStatusOverride: (next: EngineStatusPayload) => void;
}

export function useEngineStream(): EngineStreamState {
  const [token, setToken] = useState<string>(() => getStoredToken());
  const [connectNonce, setConnectNonce] = useState(0);
  const [connectionState, setConnectionState] =
    useState<ConnectionState>("connecting");
  const [status, setStatus] = useState<EngineStatusPayload | null>(null);
  const [events, setEvents] = useState<EngineEvent[]>([]);
  const [latestFrame, setLatestFrame] = useState<WsFrameData | null>(null);
  const [lastError, setLastError] = useState<string | null>(null);
  const [authRequired, setAuthRequired] = useState(false);

  const seenEventKeysRef = useRef<Set<string>>(new Set());
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const pingTimerRef = useRef<number | null>(null);
  const authRejectedRef = useRef(false);
  const generationRef = useRef(0);

  const clearTimers = useCallback(() => {
    if (reconnectTimerRef.current !== null) {
      window.clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    if (pingTimerRef.current !== null) {
      window.clearInterval(pingTimerRef.current);
      pingTimerRef.current = null;
    }
  }, []);

  const haltWsForAuth = useCallback(
    (message: string) => {
      authRejectedRef.current = true;
      setAuthRequired(true);
      setConnectionState("auth_error");
      setLastError(message);
      clearTimers();
      if (wsRef.current) {
        const active = wsRef.current;
        wsRef.current = null;
        active.close();
      }
    },
    [clearTimers],
  );

  const appendEvents = useCallback((incoming: EngineEvent[]) => {
    if (incoming.length === 0) return;
    setEvents((prev) => {
      const seen = seenEventKeysRef.current;
      const fresh: EngineEvent[] = [];
      for (const ev of incoming) {
        const key = eventKey(ev);
        if (!seen.has(key)) {
          seen.add(key);
          fresh.push(ev);
        }
      }
      if (fresh.length === 0) return prev;
      const merged = [...prev, ...fresh];
      if (merged.length <= MAX_EVENTS) return merged;
      const dropped = merged.slice(0, merged.length - MAX_EVENTS);
      for (const ev of dropped) {
        seen.delete(eventKey(ev));
      }
      return merged.slice(merged.length - MAX_EVENTS);
    });
  }, []);

  const refreshStatusInternal = useCallback(
    async (signal?: AbortSignal, expectedGen?: number) => {
      const gen = expectedGen ?? generationRef.current;
      try {
        const next = await apiClient.getStatus(signal);
        if (signal?.aborted || gen !== generationRef.current) return;
        authRejectedRef.current = false;
        setStatus(next);
        setAuthRequired(next.security.auth_required);
        setLastError(null);
      } catch (err) {
        if (isAbortError(err) || signal?.aborted || gen !== generationRef.current) {
          return;
        }
        if (err instanceof ApiError && err.status === 401) {
          haltWsForAuth("需要 Bearer Token 才能访问受保护的局域网接口");
        } else {
          setLastError(err instanceof Error ? err.message : String(err));
        }
      }
    },
    [haltWsForAuth],
  );

  const refreshEventsInternal = useCallback(
    async (signal?: AbortSignal, expectedGen?: number) => {
      const gen = expectedGen ?? generationRef.current;
      try {
        const list = await apiClient.getEvents(200, signal);
        if (signal?.aborted || gen !== generationRef.current) return;
        seenEventKeysRef.current = new Set(list.map(eventKey));
        setEvents(list);
      } catch (err) {
        if (isAbortError(err) || signal?.aborted || gen !== generationRef.current) {
          return;
        }
        if (err instanceof ApiError && err.status === 401) {
          haltWsForAuth("需要 Bearer Token 才能访问受保护的局域网接口");
        }
      }
    },
    [haltWsForAuth],
  );

  const refreshStatus = useCallback(
    () => refreshStatusInternal(),
    [refreshStatusInternal],
  );

  const refreshEvents = useCallback(
    () => refreshEventsInternal(),
    [refreshEventsInternal],
  );

  const clearEvents = useCallback(() => {
    seenEventKeysRef.current.clear();
    setEvents([]);
  }, []);

  const applyToken = useCallback((nextToken: string) => {
    const cleaned = nextToken.trim();
    authRejectedRef.current = false;
    setStoredToken(cleaned);
    setToken(cleaned);
    setLastError(null);
    setConnectNonce((n) => n + 1);
  }, []);

  const reconnect = useCallback(() => {
    authRejectedRef.current = false;
    setLastError(null);
    setConnectNonce((n) => n + 1);
  }, []);

  const setStatusOverride = useCallback((next: EngineStatusPayload) => {
    setStatus(next);
  }, []);

  useEffect(() => {
    let disposed = false;
    let attempt = 0;
    const gen = generationRef.current + 1;
    generationRef.current = gen;
    authRejectedRef.current = false;

    const abortController = new AbortController();

    const isStale = () =>
      disposed || gen !== generationRef.current || abortController.signal.aborted;

    const connect = () => {
      if (isStale() || authRejectedRef.current) return;
      setConnectionState("connecting");

      const wsUrl = buildWsUrl(token);
      let ws: WebSocket;
      try {
        ws = new WebSocket(wsUrl);
      } catch (err) {
        if (!isStale() && !authRejectedRef.current) {
          setConnectionState("closed");
          setLastError(err instanceof Error ? err.message : "WebSocket 初始化失败");
        }
        return;
      }
      wsRef.current = ws;

      ws.onopen = () => {
        if (isStale() || wsRef.current !== ws || authRejectedRef.current) {
          ws.close();
          return;
        }
        attempt = 0;
        setConnectionState("open");
        setLastError(null);
        clearTimers();
        pingTimerRef.current = window.setInterval(() => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: "ping" }));
          }
        }, PING_INTERVAL_MS);
      };

      ws.onmessage = (evt) => {
        if (isStale() || wsRef.current !== ws || authRejectedRef.current) return;
        try {
          const msg = JSON.parse(String(evt.data)) as WsServerMessage;
          if (msg.type === "status") {
            setStatus(msg.data);
            setAuthRequired(msg.data.security.auth_required);
          } else if (msg.type === "event") {
            appendEvents([msg.data]);
          } else if (msg.type === "frame") {
            setLatestFrame(msg.data);
          } else if (msg.type === "error") {
            setLastError(`[${msg.data.code}] ${msg.data.message}`);
          }
        } catch {
          // Ignore malformed frame payload.
        }
      };

      ws.onclose = (evt) => {
        if (pingTimerRef.current !== null) {
          window.clearInterval(pingTimerRef.current);
          pingTimerRef.current = null;
        }
        if (wsRef.current === ws) {
          wsRef.current = null;
        }
        if (isStale()) return;

        if (evt.code === 1008) {
          haltWsForAuth("WebSocket 鉴权失败 (1008)：请输入有效的 Bearer Token");
          return;
        }
        if (authRejectedRef.current) {
          setConnectionState("auth_error");
          return;
        }

        setConnectionState("closed");
        const delay =
          RECONNECT_DELAYS_MS[Math.min(attempt, RECONNECT_DELAYS_MS.length - 1)];
        attempt += 1;
        reconnectTimerRef.current = window.setTimeout(connect, delay);
      };

      ws.onerror = () => {
        // onclose handles state transition and reconnect scheduling.
      };
    };

    const hydrateThenConnect = async () => {
      setConnectionState("connecting");
      await Promise.all([
        refreshStatusInternal(abortController.signal, gen),
        refreshEventsInternal(abortController.signal, gen),
      ]);
      if (isStale() || authRejectedRef.current) return;
      connect();
    };

    void hydrateThenConnect();

    return () => {
      disposed = true;
      generationRef.current += 1;
      abortController.abort();
      clearTimers();
      if (wsRef.current) {
        const current = wsRef.current;
        wsRef.current = null;
        current.close();
      }
    };
  }, [
    appendEvents,
    clearTimers,
    connectNonce,
    haltWsForAuth,
    refreshEventsInternal,
    refreshStatusInternal,
    token,
  ]);

  return {
    connectionState,
    status,
    events,
    latestFrame,
    lastError,
    authRequired,
    token,
    applyToken,
    reconnect,
    refreshStatus,
    refreshEvents,
    clearEvents,
    setStatusOverride,
  };
}
