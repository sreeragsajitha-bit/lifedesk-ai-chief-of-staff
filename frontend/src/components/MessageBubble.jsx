export default function MessageBubble({ role, content, streaming = false }) {
  const isUser = role === "user";

  return (
    <div className={`msg-row ${isUser ? "msg-row-user" : "msg-row-assistant"}`}>
      <div className={`msg-bubble ${isUser ? "msg-user" : "msg-assistant"}`}>
        <div className="msg-role">{isUser ? "You" : "LifeDesk"}</div>
        <div className="msg-content">
          {content}
          {streaming && <span className="cursor-pulse" aria-hidden="true" />}
        </div>
      </div>
    </div>
  );
}
