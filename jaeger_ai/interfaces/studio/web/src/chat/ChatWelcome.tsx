import { MARK } from "../operator-pages/controls";

export function ChatWelcome() {
  return (
    <div className="empty">
      <div className="hero-mark">{MARK}</div>
      <h2>What can I help with?</h2>
      <p>Your robot, ready when you are.</p>
    </div>
  );
}
