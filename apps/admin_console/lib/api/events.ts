import { fetchFromApi, getApiBase } from "./client";
import type { RealtimeEvent } from "./types";

const REALTIME_EVENT_TYPES = [
  "SESSION_STATE_CHANGED",
  "FRAME_PROCESSED",
  "PROPOSAL_READY",
  "RECEIPT_ISSUED",
  "ENROLLMENT_SUBMITTED",
  "ENROLLMENT_DECIDED",
  "ATTENDANCE_APPEALED",
  "ATTENDANCE_APPEAL_REVIEWED",
  "CORRECTION_SUBMITTED",
  "CORRECTION_REVIEWED",
  "DASHBOARD_STATS_UPDATED",
];

/**
 * Subscribes to live institutional Server-Sent Events (SSE) with authenticated channel filtering.
 * Uses short-lived single-purpose SSE tickets and exponential reconnection backoff.
 */
export function subscribeToRealtimeEvents(
  channels: string[],
  onEvent: (event: RealtimeEvent) => void,
  onError?: (err: any) => void,
  onStatusChange?: (status: "connected" | "reconnecting" | "offline") => void
): () => void {
  if (typeof window === "undefined" || !("EventSource" in window)) {
    onStatusChange?.("offline");
    return () => {};
  }

  let closed = false;
  let eventSource: EventSource | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let retryAttempt = 0;

  const handleMessage = (e: MessageEvent) => {
    try {
      const data = JSON.parse(e.data) as RealtimeEvent;
      retryAttempt = 0;
      onStatusChange?.("connected");
      onEvent(data);
    } catch {
      // Ignore heartbeat / non-JSON comment frames
    }
  };

  const scheduleReconnect = (err?: any) => {
    if (onError && err !== undefined) onError(err);
    if (closed) return;
    // Never give up permanently: a dashboard left open through a backend
    // restart must recover on its own. Retry forever with capped exponential
    // backoff + jitter until the caller unsubscribes.
    onStatusChange?.("reconnecting");
    const backoffMs = Math.min(30000, 1000 * Math.pow(2, retryAttempt));
    const delayMs = backoffMs + Math.floor(Math.random() * 250);
    retryAttempt += 1;
    reconnectTimer = setTimeout(connect, delayMs);
  };

  const connect = async () => {
    if (closed) return;
    try {
      const ticketData = await fetchFromApi<{ ticket: string; expires_in_seconds: number }>("/events/ticket", {
        method: "POST",
        body: JSON.stringify({ channels }),
      });
      if (closed) return;
      if (!ticketData?.ticket) {
        throw new Error("Failed to obtain scoped SSE stream ticket");
      }

      const encodedChannels = encodeURIComponent(channels.join(","));
      const encodedTicket = encodeURIComponent(ticketData.ticket);
      const streamUrl = `${getApiBase()}/events/stream?channels=${encodedChannels}&ticket=${encodedTicket}`;

      eventSource = new EventSource(streamUrl);
      eventSource.onopen = () => {
        retryAttempt = 0;
        onStatusChange?.("connected");
      };
      eventSource.onmessage = handleMessage;
      REALTIME_EVENT_TYPES.forEach((evtType) => {
        eventSource?.addEventListener(evtType, handleMessage as EventListener);
      });
      eventSource.onerror = (err) => {
        eventSource?.close();
        eventSource = null;
        scheduleReconnect(err);
      };
    } catch (err) {
      scheduleReconnect(err);
    }
  };

  void connect();

  return () => {
    closed = true;
    if (reconnectTimer) clearTimeout(reconnectTimer);
    eventSource?.close();
  };
}
