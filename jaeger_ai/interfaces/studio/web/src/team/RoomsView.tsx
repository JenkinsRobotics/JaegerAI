import { useCallback, useEffect, useState } from "react";
import { teamApi, type RoomItem, type RoomMessage } from "./teamApi";
import "./teamViews.css";

const DEFAULT_BOT_MEMBERS = ["coder", "ops", "researcher", "creator"];
const QUICK_EMOJIS = ["✅", "🔥", "👀", "🚀"];

export function RoomsView() {
  const [rooms, setRooms] = useState<RoomItem[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [messages, setMessages] = useState<RoomMessage[]>([]);
  const [composer, setComposer] = useState("");
  const [replyTo, setReplyTo] = useState<RoomMessage | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [showPack, setShowPack] = useState(false);
  const [newName, setNewName] = useState("");
  const [newKind, setNewKind] = useState<"group" | "channel">("group");
  const [newMembers, setNewMembers] = useState<string[]>(["coder", "ops"]);
  const [packMd, setPackMd] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  const loadRooms = useCallback(async (signal?: AbortSignal) => {
    try {
      const res = await teamApi.listRooms(signal);
      setRooms(res.rooms || []);
      setSelectedId((prev) => prev || res.rooms?.[0]?.room_id || "");
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError((e as Error).message);
    }
  }, []);

  const loadMessages = useCallback(async (roomId: string, signal?: AbortSignal) => {
    if (!roomId) {
      setMessages([]);
      return;
    }
    try {
      const res = await teamApi.listRoomMessages(roomId, signal);
      setMessages(res.messages || []);
      void teamApi.markRead(roomId).catch(() => undefined);
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    void loadRooms(ac.signal);
    return () => ac.abort();
  }, [loadRooms]);

  useEffect(() => {
    const ac = new AbortController();
    void loadMessages(selectedId, ac.signal);
    return () => ac.abort();
  }, [selectedId, loadMessages]);

  const selectedRoom = rooms.find((r) => r.room_id === selectedId) || null;

  const handleCreateRoom = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setBusy(true);
    setError("");
    try {
      const res = await teamApi.createRoom({
        name: newName.trim(),
        kind: newKind,
        members: newMembers.length ? newMembers : ["coder"],
        lead_bot_id: newMembers[0] || "coder",
      });
      setNewName("");
      setShowCreate(false);
      await loadRooms();
      setSelectedId(res.room.room_id);
      setStatus(`Created #${res.room.slug}`);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedRoom || !composer.trim()) return;
    setBusy(true);
    setError("");
    try {
      await teamApi.postRoomMessage(selectedRoom.room_id, {
        text: composer.trim(),
        reply_to_id: replyTo?.entry_id || "",
        async_turn: true,
      });
      setComposer("");
      setReplyTo(null);
      await loadMessages(selectedRoom.room_id);
      setStatus("Sent to room — bots responding in background.");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleReact = async (entryId: string, emoji: string) => {
    if (!selectedRoom) return;
    try {
      const res = await teamApi.toggleReaction(selectedRoom.room_id, entryId, emoji);
      setMessages((prev) => prev.map((m) => (m.entry_id === entryId ? res.message : m)));
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const handleImportPack = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!packMd.trim()) return;
    setBusy(true);
    setError("");
    try {
      const res = await teamApi.importTeamPack(packMd);
      setPackMd("");
      setShowPack(false);
      await loadRooms();
      setStatus(`Imported team pack "${res.pack_name}" (${res.rooms.length} rooms, ${res.bots.length} bots).`);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleExportPack = async () => {
    setError("");
    try {
      const res = await teamApi.exportTeamPack();
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(res.markdown);
        setStatus("Copied TEAM.md export to clipboard.");
      } else {
        setPackMd(res.markdown);
        setShowPack(true);
      }
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <section className="jg-team-page" aria-label="Group rooms">
      <header className="jg-team-head">
        <div>
          <h2>Group Rooms &amp; Context Channels</h2>
          <p>Multi-bot `@mention` coordination, quote-replies, reactions, and 1-file `TEAM.md` packs.</p>
        </div>
        <div className="jg-team-actions">
          <button type="button" className="jg-team-btn primary" onClick={() => setShowCreate((v) => !v)}>
            {showCreate ? "Close" : "+ New Room"}
          </button>
          <button type="button" className="jg-team-btn" onClick={() => setShowPack((v) => !v)}>
            Import TEAM.md
          </button>
          <button type="button" className="jg-team-btn" onClick={() => void handleExportPack()}>
            Export TEAM.md
          </button>
          <button type="button" className="jg-team-btn" onClick={() => { void loadRooms(); if (selectedId) void loadMessages(selectedId); }}>
            Refresh
          </button>
        </div>
      </header>

      {error ? <div className="banner error" role="alert">{error}</div> : null}
      {status ? <div className="banner" role="status">{status}</div> : null}

      {showCreate && (
        <form className="jg-team-form" onSubmit={(e) => void handleCreateRoom(e)}>
          <input
            aria-label="Room name"
            placeholder="Room name (e.g. Launch War Room)"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            required
          />
          <select aria-label="Room kind" value={newKind} onChange={(e) => setNewKind(e.target.value as "group" | "channel")}>
            <option value="group">Group Room (multi-bot collaboration)</option>
            <option value="channel">Context Channel (shared instructions &amp; folder)</option>
          </select>
          <div className="jg-team-actions" role="group" aria-label="Room members">
            {DEFAULT_BOT_MEMBERS.map((bid) => {
              const active = newMembers.includes(bid);
              return (
                <button
                  key={bid}
                  type="button"
                  className={`jg-team-btn${active ? " primary" : ""}`}
                  aria-pressed={active}
                  onClick={() =>
                    setNewMembers((prev) => (prev.includes(bid) ? prev.filter((x) => x !== bid) : [...prev, bid]))
                  }
                >
                  @{bid}
                </button>
              );
            })}
          </div>
          <button type="submit" className="jg-team-btn primary" disabled={busy}>
            Create Room
          </button>
        </form>
      )}

      {showPack && (
        <form className="jg-team-form" onSubmit={(e) => void handleImportPack(e)}>
          <textarea
            aria-label="TEAM.md markdown"
            rows={7}
            placeholder={"---\nname: Launch Squad\nlead: coder\nbots:\n  - id: coder\n    name: Coder\n    specialty: Code & tests\nrooms:\n  - name: Launch Room\n    members: [coder, ops]\n---\n\n# Playbook"}
            value={packMd}
            onChange={(e) => setPackMd(e.target.value)}
          />
          <button type="submit" className="jg-team-btn primary" disabled={busy}>
            Install TEAM.md Pack
          </button>
        </form>
      )}

      <div className="jg-team-split">
        <aside className="jg-team-list" aria-label="Rooms list">
          {rooms.length === 0 ? (
            <p className="dim">No rooms yet. Create one or import a TEAM.md pack.</p>
          ) : (
            rooms.map((rm) => (
              <button
                key={rm.room_id}
                type="button"
                className="jg-team-row"
                aria-current={rm.room_id === selectedId ? "true" : undefined}
                onClick={() => setSelectedId(rm.room_id)}
              >
                <span className="jg-team-row-meta">
                  <strong>{rm.kind === "channel" ? `#${rm.slug}` : rm.name}</strong>
                  <small>{rm.members.map((m) => `@${m}`).join(" · ") || "No members"}</small>
                </span>
                {rm.badge && rm.badge.dot !== "none" ? (
                  <span className={`jg-sync-dot ${rm.badge.dot}`} aria-label={rm.badge.dot === "amber" ? "Waiting" : "Unread"} />
                ) : null}
              </button>
            ))
          )}
        </aside>

        <div className="jg-team-detail">
          {selectedRoom ? (
            <>
              <div className="jg-team-head">
                <div>
                  <strong>{selectedRoom.name}</strong>{" "}
                  <span className="jg-team-pill">{selectedRoom.kind}</span>
                  <p>{selectedRoom.description || `Lead: @${selectedRoom.lead_bot_id || "auto"} · ${selectedRoom.members.map((m) => `@${m}`).join(", ")}`}</p>
                </div>
              </div>

              <div className="jg-team-messages" aria-label="Room messages">
                {messages.length === 0 ? (
                  <p className="dim">Mention `@coder`, `@ops`, or `@all` — or post directly to auto-route to the best specialist.</p>
                ) : (
                  messages.map((m) => (
                    <article key={m.entry_id} className="jg-room-msg">
                      <div className="jg-room-msg-head">
                        <span>
                          <strong>@{m.author}</strong> {m.round_num > 0 ? `· round ${m.round_num}` : ""}
                        </span>
                        <button type="button" className="jg-rx-chip" onClick={() => setReplyTo(m)}>
                          Reply
                        </button>
                      </div>
                      {m.reply_to_preview ? <div className="jg-room-quote">{m.reply_to_preview}</div> : null}
                      <div>{m.content}</div>
                      <div className="jg-room-reactions">
                        {Object.entries(m.reactions || {}).map(([emoji, actors]) => (
                          <button
                            key={emoji}
                            type="button"
                            className="jg-rx-chip"
                            onClick={() => void handleReact(m.entry_id, emoji)}
                          >
                            {emoji} {actors.length}
                          </button>
                        ))}
                        {QUICK_EMOJIS.filter((em) => !(m.reactions && em in m.reactions)).map((em) => (
                          <button
                            key={em}
                            type="button"
                            className="jg-rx-chip"
                            aria-label={`React ${em}`}
                            onClick={() => void handleReact(m.entry_id, em)}
                          >
                            {em}
                          </button>
                        ))}
                      </div>
                    </article>
                  ))
                )}
              </div>

              <form className="jg-team-form" onSubmit={(e) => void handleSend(e)}>
                {replyTo ? (
                  <div className="jg-room-quote">
                    Replying to @{replyTo.author}: {replyTo.content.slice(0, 120)}{" "}
                    <button type="button" className="jg-rx-chip" onClick={() => setReplyTo(null)}>
                      ×
                    </button>
                  </div>
                ) : null}
                <textarea
                  aria-label="Room message"
                  rows={2}
                  placeholder={`Message ${selectedRoom.name} (use @coder, @ops, or @all)…`}
                  value={composer}
                  onChange={(e) => setComposer(e.target.value)}
                />
                <div className="jg-team-actions">
                  <button type="submit" className="jg-team-btn primary" disabled={busy || !composer.trim()}>
                    Send to Room
                  </button>
                </div>
              </form>
            </>
          ) : (
            <p className="dim">Select or create a Group Room to begin collaborating.</p>
          )}
        </div>
      </div>
    </section>
  );
}
