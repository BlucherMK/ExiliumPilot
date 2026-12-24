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

  const refreshStatus = useCallback(async () => {
    try {
      const next = await apiClient.getStatus();
      setStatus(next);
      setAuthRequired(next.security.auth_required);
      setLastError(null);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setAuthRequired(true);
        setConnectionState("auth_error");
        setLastError("需要 Bearer Token 才能访问受保护的局域网接口");
      } else {
        setLastError(err instanceof Error ? err.message : String(err));
      }
    }
  }, []);

  const refreshEvents = useCallback(async () => {
    try {
      const list = await apiClient.getEvents(200);
      seenEventKeysRef.current = new Set(list.map(eventKey));
      setEvents(list);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setAuthRequired(true);
      }
    }
  }, []);

  const clearEvents = useCallback(() => {
    seenEventKeysRef.current.clear();
    setEvents([]);
  }, []);

  const applyToken = useCallback((nextToken: string) => {
    const cleaned = nextToken.trim();
    setStoredToken(cleaned);
    setToken(cleaned);
    setLastError(null);
    setConnectNonce((n) => n + 1);
  }, []);

  const reconnect = useCallback(() => {
    setLastError(null);
    setConnectNonce((n) => n + 1);
  }, []);

  const setStatusOverride = useCallback((next: EngineStatusPayload) => {
    setStatus(next);
  }, []);

  useEffect(() => {
    let disposed = false;
    let reconnectTimer: number | null = null;
    let pingTimer: number | null = null;
    let attempt = 0;

    const hydrate = async () => {
      await Promise.all([refreshStatus(), refreshEvents()]);
    };
    void hydrate();

    const connect = () => {
      if (disposed) return;
      setConnectionState("connecting");

      const wsUrl = buildWsUrl(token);
      let ws: WebSocket;
      try {
        ws = new WebSocket(wsUrl);
      } catch (err) {
        setConnectionState("closed");
        setLastError(err instanceof Error ? err.message : "WebSocket 初始化失败");
        return;
      }
      wsRef.current = ws;

      ws.onopen = () => {
        if (disposed || wsRef.current !== ws) return;
        attempt = 0;
        setConnectionState("open");
        setLastError(null);
        pingTimer = window.setInterval(() => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: "ping" }));
          }
        }, PING_INTERVAL_MS);
      };

      ws.onmessage = (evt) => {
        if (disposed || wsRef.current !== ws) return;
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
        if (pingTimer !== null) {
          window.clearInterval(pingTimer);
          pingTimer = null;
        }
        if (wsRef.current === ws) {
          wsRef.current = null;
        }
        if (disposed) return;

        if (evt.code === 1008) {
          setConnectionState("auth_error");
          setAuthRequired(true);
          setLastError("WebSocket 鉴权失败 (1008)：请输入有效的 Bearer Token");
          return;
        }

        setConnectionState("closed");
        const delay =
          RECONNECT_DELAYS_MS[Math.min(attempt, RECONNECT_DELAYS_MS.length - 1)];
        attempt += 1;
        reconnectTimer = window.setTimeout(connect, delay);
      };

      ws.onerror = () => {
        // onclose handles state transition and reconnect scheduling.
      };
    };

    connect();

    return () => {
      disposed = true;
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      if (pingTimer !== null) window.clearInterval(pingTimer);
      if (wsRef.current) {
        const current = wsRef.current;
        wsRef.current = null;
        current.close();
      }
    };
  }, [appendEvents, connectNonce, refreshEvents, refreshStatus, token]);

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
