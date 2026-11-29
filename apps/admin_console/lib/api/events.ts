import { fetchFromApi, getApiBase, getAuthToken } from "./client";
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

  const token = getAuthToken();
  if (!token) {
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
    if (!closed && retryAttempt < 5) {
      onStatusChange?.("reconnecting");
      const delayMs = Math.min(30000, 1000 * Math.pow(2, retryAttempt));
      retryAttempt += 1;
      reconnectTimer = setTimeout(connect, delayMs);
    } else if (retryAttempt >= 5) {
      onStatusChange?.("offline");
    }
  };

  const connect = async () => {
    if (closed) return;
    try {
      const ticketData = await fetchFromApi<{ ticket: string; expires_in_seconds: number }>("/events/ticket", {
        method: "POST",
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

  connect();

  return () => {
    closed = true;
    if (reconnectTimer) clearTimeout(reconnectTimer);
    eventSource?.close();
  };
}
