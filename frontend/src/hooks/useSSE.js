import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE_URL } from "../api/client";

function parseSseBlock(rawBlock) {
  const lines = rawBlock.split("\n");
  let eventName = "message";
  const dataLines = [];

  for (const line of lines) {
    if (!line || line.startsWith(":")) continue;
    if (line.startsWith("event:")) {
      eventName = line.slice("event:".length).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice("data:".length).trimStart());
    }
  }

  if (dataLines.length === 0) return null;
  const rawData = dataLines.join("\n");
  return { event: eventName, data: JSON.parse(rawData) };
}

export function useSSE() {
  const [isStreaming, setIsStreaming] = useState(false);
  const [error, setError] = useState(null);
  const abortControllerRef = useRef(null);

  const cancelStream = useCallback(() => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    setIsStreaming(false);
  }, []);

  useEffect(() => {
    return () => {
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
    };
  }, []);

  const clearError = useCallback(() => setError(null), []);

  const sendMessage = useCallback(
    async ({ message, conversationId = null, onEvent }) => {
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }

      const controller = new AbortController();
      abortControllerRef.current = controller;
      setIsStreaming(true);
      setError(null);

      try {
        const bodyPayload = { message };
        if (conversationId !== null && conversationId !== undefined) {
          bodyPayload.conversation_id = conversationId;
        }

        const response = await fetch(`${API_BASE_URL}/api/chat`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(bodyPayload),
          signal: controller.signal,
        });

        if (!response.ok) {
          let detail = `Chat request failed (HTTP ${response.status})`;
          try {
            const errJson = await response.json();
            if (errJson?.detail) {
              detail =
                typeof errJson.detail === "string"
                  ? errJson.detail
                  : JSON.stringify(errJson.detail);
            }
          } catch {
            // Keep default HTTP error message.
          }
          throw new Error(detail);
        }

        if (!response.body) {
          throw new Error("Streaming response body is unavailable.");
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";

        const dispatchBlock = (block) => {
          const trimmed = block.trim();
          if (!trimmed) return;
          let parsed;
          try {
            parsed = parseSseBlock(trimmed);
          } catch {
            throw new Error("Received malformed SSE event JSON from server.");
          }
          if (!parsed) return;

          if (parsed.event === "error") {
            const msg = parsed.data?.message || "An error occurred while streaming.";
            setError(msg);
          }
          if (onEvent) {
            onEvent(parsed.event, parsed.data);
          }
        };

        while (true) {
          const { value, done } = await reader.read();
          if (done) {
            buffer += decoder.decode();
            break;
          }
          buffer += decoder.decode(value, { stream: true });
          buffer = buffer.replace(/\r\n/g, "\n");

          let boundaryIndex = buffer.indexOf("\n\n");
          while (boundaryIndex !== -1) {
            const block = buffer.slice(0, boundaryIndex);
            buffer = buffer.slice(boundaryIndex + 2);
            dispatchBlock(block);
            boundaryIndex = buffer.indexOf("\n\n");
          }
        }

        buffer = buffer.replace(/\r\n/g, "\n");
        if (buffer.trim()) {
          dispatchBlock(buffer);
        }
      } catch (err) {
        if (err?.name === "AbortError") {
          return;
        }
        const msg = err instanceof Error ? err.message : "Failed to connect to LifeDesk backend.";
        setError(msg);
      } finally {
        if (abortControllerRef.current === controller) {
          abortControllerRef.current = null;
        }
        setIsStreaming(false);
      }
    },
    []
  );

  return {
    isStreaming,
    error,
    sendMessage,
    cancelStream,
    clearError,
  };
}
