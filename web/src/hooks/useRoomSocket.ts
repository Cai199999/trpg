import { useEffect, useRef } from "react";
import { getToken } from "../api/http";

export function useRoomSocket(
  roomId: number | null,
  profileId: number | null,
  mode: string,
  lastSeq: number,
  onEvent: () => void,
  enabled = true
): void {
  const callbackRef = useRef(onEvent);
  callbackRef.current = onEvent;
  const seqRef = useRef(lastSeq);
  seqRef.current = lastSeq;

  useEffect(() => {
    if (!enabled || !roomId || !profileId || !mode) return;
    let closed = false;
    let retryTimer: number | null = null;
    let socket: WebSocket | null = null;
    let pending: number | null = null;

    const schedule = () => {
      if (pending !== null) return;
      pending = window.setTimeout(() => {
        pending = null;
        callbackRef.current();
      }, 200);
    };

    const connect = () => {
      if (closed) return;
      const protocol = window.location.protocol === "https:" ? "wss" : "ws";
      const token = getToken();
      const params = new URLSearchParams({
        profile_id: String(profileId),
        mode,
        last_seq: String(seqRef.current || 0),
      });
      if (token) params.set("token", token);
      socket = new WebSocket(
        `${protocol}://${window.location.host}/ws/rooms/${roomId}?${params.toString()}`
      );
      socket.onmessage = (event) => {
        try {
          const message = JSON.parse(event.data);
          if (message.kind === "event") {
            seqRef.current = Math.max(seqRef.current || 0, Number(message.seq) || 0);
            schedule();
          }
        } catch {
          /* ignore malformed frames */
        }
      };
      socket.onclose = () => {
        if (closed) return;
        retryTimer = window.setTimeout(connect, 2000);
      };
      socket.onerror = () => {
        socket?.close();
      };
    };

    connect();
    return () => {
      closed = true;
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      if (pending !== null) window.clearTimeout(pending);
      if (socket) {
        socket.onclose = null;
        socket.close();
      }
    };
  }, [roomId, profileId, mode, enabled]);
}
