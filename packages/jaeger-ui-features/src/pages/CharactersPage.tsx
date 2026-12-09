import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Briefcase,
  Building2,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  Info,
  Pencil,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  Upload,
  Users,
} from "lucide-react";
import { characterLibrary } from "../characters";
import { EmptyState, StatusBadge } from "./WorkspaceChrome";
import type { ModelCatalogEntry } from "./ModelsPage";

export interface CharacterCardItem {
  character_id: string;
  name: string;
  mode: "companion" | "roleplay" | string;
  role: string;
  personality: string;
  style: string;
  mannerisms: string[];
  backstory: string;
  first_message: string;
  share_owner_memory: boolean;
  voice_id: string;
  avatar_kind: string;
  avatar_pack: string;
  portrait: string;
  tags: string[];
  source: string;
}

export interface OfficeTeamRole {
  role_id: string;
  title: string;
  mission: string;
  default_model: string;
  allowed_tools: string[];
  requires_owner_approval_for: string[];
  status: string;
  office_zone: string;
  character_id: string;
  enabled: boolean;
}

interface CompanionIdentity {
  ai_name: string;
  owner_name: string;
  voice_id: string;
  personality: string;
  mission: string;
}

type CharactersTab = "characters" | "team" | "create";

const VOICE_OPTIONS = [
  { id: "af_heart", label: "Heart (Warm, Expressive)" },
  { id: "af_nicole", label: "Nicole (Bright, Soft)" },
  { id: "bf_alice", label: "Alice (Crisp, British)" },
  { id: "bm_george", label: "George (Calm, British)" },
  { id: "bm_fable", label: "Fable (Theatrical)" },
  { id: "am_adam", label: "Adam (Direct, Deep)" },
  { id: "am_echo", label: "Echo (Dry, Steady)" },
  { id: "am_liam", label: "Liam (Grounded)" },
];

const OFFICE_ZONES = [
  { id: "engineering", label: "Engineering Pod" },
  { id: "studio", label: "Media Studio" },
  { id: "research", label: "Research & Ops" },
  { id: "command", label: "Command Desk" },
  { id: "lounge", label: "Lounge / Standby" },
];

const QUICK_MOVES: Array<{ label: string; move?: string; gesture?: string; emotion?: string }> = [
  { label: "Raise Hands", move: "raise_hands", emotion: "joy" },
  { label: "Wave", gesture: "wave", emotion: "joy" },
  { label: "Celebrate", move: "celebrate", emotion: "excited" },
  { label: "Heart", move: "heart", emotion: "love" },
  { label: "Bow", move: "bow", emotion: "neutral" },
  { label: "Spin", move: "spin", emotion: "excited" },
  { label: "Dance", move: "dance", emotion: "singing" },
  { label: "Nod", gesture: "nod", emotion: "joy" },
];

// Exclude the 4 work specialist roles from starter character cards — those belong in Digital Office Team!
const WORK_AGENT_IDS = new Set([
  "systems_principal",
  "reliability_auditor",
  "research_strategist",
  "robotics_architect",
]);

function zoneLabel(zone: string): string {
  return OFFICE_ZONES.find((z) => z.id === zone)?.label || zone;
}

export function CharactersPage({
  baseUrl,
  models = [],
  onActiveCharacterChanged,
  onOpenOffice,
}: {
  baseUrl: string;
  models?: ModelCatalogEntry[];
  onActiveCharacterChanged?: (characterId: string | null) => void;
  onOpenOffice?: () => void;
}) {
  const [tab, setTab] = useState<CharactersTab>("characters");
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState("");
  const [errorMsg, setErrorMsg] = useState("");
  const [showLayerGuide, setShowLayerGuide] = useState(true);
  const [showStarters, setShowStarters] = useState(false);

  const [activeCharId, setActiveCharId] = useState<string | null>(null);
  const [identity, setIdentity] = useState<CompanionIdentity>({
    ai_name: "Jaeger",
    owner_name: "Owner",
    voice_id: "af_heart",
    personality: "",
    mission: "",
  });
  const [characters, setCharacters] = useState<CharacterCardItem[]>([]);
  const [officeTeam, setOfficeTeam] = useState<OfficeTeamRole[]>([]);

  // Core companion editor
  const [editingCore, setEditingCore] = useState(false);
  const [coreDraft, setCoreDraft] = useState<CompanionIdentity>({
    ai_name: "Jaeger",
    owner_name: "Owner",
    voice_id: "af_heart",
    personality: "",
    mission: "",
  });
  const [savingCore, setSavingCore] = useState(false);

  // Character card inline editor
  const [editingCharId, setEditingCharId] = useState<string>("");
  const [charDraft, setCharDraft] = useState<{
    name: string;
    mode: "companion" | "roleplay";
    role: string;
    personality: string;
    style: string;
    mannerisms: string;
    backstory: string;
    voice_id: string;
    share_owner_memory: boolean;
  } | null>(null);
  const [savingChar, setSavingChar] = useState(false);
  const [uploadingVrmFor, setUploadingVrmFor] = useState("");
  const vrmInputRef = useRef<HTMLInputElement | null>(null);
  const vrmTargetRef = useRef<string>("");
  const portraitInputRef = useRef<HTMLInputElement | null>(null);
  const portraitTargetRef = useRef<string>("");
  const [uploadingPortraitFor, setUploadingPortraitFor] = useState("");

  // Create form state
  const [draftName, setDraftName] = useState("");
  const [draftMode, setDraftMode] = useState<"companion" | "roleplay">("companion");
  const [draftRole, setDraftRole] = useState("");
  const [draftPersonality, setDraftPersonality] = useState("");
  const [draftStyle, setDraftStyle] = useState("");
  const [draftMannerisms, setDraftMannerisms] = useState("");
  const [draftBackstory, setDraftBackstory] = useState("");
  const [draftVoice, setDraftVoice] = useState("af_heart");
  const [draftShareMem, setDraftShareMem] = useState(true);
  const [creating, setCreating] = useState(false);

  // Import state
  const [importing, setImporting] = useState(false);
  const [importBusyLabel, setImportBusyLabel] = useState("");
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [performingMove, setPerformingMove] = useState("");

  // Digital Office Team builder state
  const [showHireForm, setShowHireForm] = useState(false);
  const [editingRoleId, setEditingRoleId] = useState<string>("");
  const [roleDraft, setRoleDraft] = useState<{
    role_id: string;
    title: string;
    mission: string;
    office_zone: string;
    default_model: string;
    character_id: string;
    allowed_tools: string;
    requires_owner_approval_for: string;
    enabled: boolean;
  }>({
    role_id: "",
    title: "",
    mission: "",
    office_zone: "engineering",
    default_model: "",
    character_id: "",
    allowed_tools: "read_file, write_file, web_search, memory_recall",
    requires_owner_approval_for: "",
    enabled: true,
  });
  const [officeAction, setOfficeAction] = useState<"save" | "toggle" | "remove" | null>(null);
  const officeRevision = useRef(0);
  const officeBusy = officeAction !== null || loading;
  const savingRole = officeAction === "save";

  const refresh = useCallback(async () => {
    const teamRevision = officeRevision.current;
    setLoading(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}/v1/characters`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setActiveCharId(data.active_character_id || null);
      if (data.identity) setIdentity(data.identity);
      setCharacters(Array.isArray(data.characters) ? data.characters : []);
      if (teamRevision === officeRevision.current) {
        setOfficeTeam(Array.isArray(data.office_team) ? data.office_team : []);
      }
    } catch {
      setErrorMsg("Could not load characters & team from Gateway.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const starterPresets = useMemo(() => {
    const existingIds = new Set(characters.map((c) => c.character_id));
    return characterLibrary.filter(
      (c) => !WORK_AGENT_IDS.has(c.character_id) && !existingIds.has(c.character_id)
    );
  }, [characters]);

  const openCharEditor = (card: CharacterCardItem) => {
    if (editingCharId === card.character_id) {
      setEditingCharId("");
      setCharDraft(null);
      return;
    }
    setEditingCharId(card.character_id);
    setCharDraft({
      name: card.name,
      mode: card.mode === "roleplay" ? "roleplay" : "companion",
      role: card.role || "",
      personality: card.personality || "",
      style: card.style || "",
      mannerisms: (card.mannerisms || []).join("; "),
      backstory: card.backstory || "",
      voice_id: card.voice_id || "af_heart",
      share_owner_memory: card.share_owner_memory !== false,
    });
  };

  const saveCharEdit = async (card: CharacterCardItem) => {
    if (!charDraft || !charDraft.name.trim()) return;
    setSavingChar(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await fetch(`${baseUrl}/v1/characters`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...card,
          name: charDraft.name.trim(),
          mode: charDraft.mode,
          role: charDraft.role.trim(),
          personality: charDraft.personality.trim(),
          style: charDraft.style.trim(),
          mannerisms: charDraft.mannerisms
            .split(";")
            .map((s) => s.trim())
            .filter(Boolean),
          backstory: charDraft.backstory.trim(),
          voice_id: charDraft.voice_id,
          share_owner_memory: charDraft.share_owner_memory,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.error || "Could not update character.");
      } else {
        setNotice(`Saved updates to ${charDraft.name.trim()}.`);
        setEditingCharId("");
        setCharDraft(null);
        await refresh();
      }
    } catch {
      setErrorMsg("Gateway unreachable while saving character.");
    } finally {
      setSavingChar(false);
    }
  };

  const handleAttachVrm = async (characterId: string, file: File) => {
    setUploadingVrmFor(characterId);
    setErrorMsg("");
    setNotice("");
    try {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("read failed"));
        reader.readAsDataURL(file);
      });
      const res = await fetch(`${baseUrl}/v1/characters/${encodeURIComponent(characterId)}/vrm`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: file.name, vrm_base64: dataUrl }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.error || "Could not attach 3D VRM avatar.");
      } else {
        setNotice(`Attached 3D VRM (${file.name}) to ${data.character?.name || characterId}.`);
        await refresh();
      }
    } catch {
      setErrorMsg("Failed to upload .vrm file.");
    } finally {
      setUploadingVrmFor("");
    }
  };

  const handleAttachPortrait = async (characterId: string, file: File) => {
    setUploadingPortraitFor(characterId);
    setErrorMsg("");
    setNotice("");
    try {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("read failed"));
        reader.readAsDataURL(file);
      });
      const res = await fetch(`${baseUrl}/v1/characters/${encodeURIComponent(characterId)}/portrait`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: file.name, image_base64: dataUrl }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.error || "Could not attach 2D portrait.");
      } else {
        setNotice(`Attached 2D portrait (${file.name}) to ${data.character?.name || characterId} — ready in the Chat avatar window.`);
        await refresh();
      }
    } catch {
      setErrorMsg("Failed to upload portrait image.");
    } finally {
      setUploadingPortraitFor("");
    }
  };

  const activateCharacter = async (cid: string | null) => {
    setErrorMsg("");
    setNotice("");
    try {
      const target = cid || "default";
      const res = await fetch(`${baseUrl}/v1/characters/${encodeURIComponent(target)}/activate`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.error || "Could not switch character.");
        return;
      }
      const next = data.active_character_id || null;
      setActiveCharId(next);
      onActiveCharacterChanged?.(next);
      setNotice(
        next
          ? `Active character set to ${data.character?.name || next}.`
          : `Using your default companion (${identity.ai_name}).`
      );
    } catch {
      setErrorMsg("Gateway unreachable while switching character.");
    }
  };

  const addStarterCard = async (preset: (typeof characterLibrary)[number], activate = true) => {
    setErrorMsg("");
    setNotice("");
    try {
      const res = await fetch(`${baseUrl}/v1/characters`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          character_id: preset.character_id,
          name: preset.name,
          mode: preset.character_id === "assistant" ? "companion" : "roleplay",
          role: preset.name,
          personality: preset.style,
          style: preset.style,
          voice_id: preset.voice_id || "af_heart",
          avatar_kind: preset.portrait ? "image" : "flat",
          portrait: preset.portrait || "",
          share_owner_memory: true,
          activate,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.error || `Could not add ${preset.name}.`);
        return;
      }
      setNotice(`Added ${preset.name} to your characters${activate ? " and activated it" : ""}.`);
      if (activate) onActiveCharacterChanged?.(data.active_character_id || null);
      await refresh();
    } catch {
      setErrorMsg(`Gateway unreachable while adding ${preset.name}.`);
    }
  };

  const toggleMemoryShare = async (card: CharacterCardItem, nextShare: boolean) => {
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}/v1/characters`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...card, share_owner_memory: nextShare }),
      });
      if (!res.ok) throw new Error("save failed");
      setCharacters((prev) =>
        prev.map((c) => (c.character_id === card.character_id ? { ...c, share_owner_memory: nextShare } : c))
      );
      setNotice(
        nextShare
          ? `${card.name} can now see your shared personal memory.`
          : `${card.name} now uses isolated character memory only.`
      );
    } catch {
      setErrorMsg("Could not update memory sharing.");
    }
  };

  const deleteCharacter = async (card: CharacterCardItem) => {
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}/v1/characters/${encodeURIComponent(card.character_id)}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error("delete failed");
      setNotice(`Removed ${card.name}.`);
      await refresh();
    } catch {
      setErrorMsg(`Could not remove ${card.name}.`);
    }
  };

  const promoteToAvatarPack = async (card: CharacterCardItem) => {
    setErrorMsg("");
    setNotice("");
    try {
      const res = await fetch(`${baseUrl}/v1/characters/${encodeURIComponent(card.character_id)}/promote-pack`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "promote failed");
      setNotice(`Promoted ${card.name} to canonical avatar/v1 pack (${data.adapter}) at ${data.pack_dir}.`);
      await refresh();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : `Could not promote ${card.name} to an avatar pack.`);
    }
  };

  const exportCard = async (card: CharacterCardItem) => {
    try {
      const res = await fetch(`${baseUrl}/v1/characters/${encodeURIComponent(card.character_id)}/export`);
      const data = await res.json();
      if (!res.ok || !data.card) throw new Error("export failed");
      const blob = new Blob([JSON.stringify(data.card, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${card.character_id}.ccv3.json`;
      a.click();
      URL.revokeObjectURL(url);
      setNotice(`Exported ${card.name} as portable Character Card V3 JSON.`);
    } catch {
      setErrorMsg(`Could not export ${card.name}.`);
    }
  };

  const handleSaveCore = async () => {
    if (!coreDraft.ai_name.trim()) return;
    setSavingCore(true);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}/v1/identity`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ai_name: coreDraft.ai_name.trim(),
          personality: coreDraft.personality.trim(),
          mission: coreDraft.mission.trim(),
          voice_id: coreDraft.voice_id,
        }),
      });
      if (!res.ok) throw new Error("save failed");
      setIdentity({ ...coreDraft, ai_name: coreDraft.ai_name.trim() });
      setEditingCore(false);
      setNotice(`Updated your companion (${coreDraft.ai_name.trim()}).`);
    } catch {
      setErrorMsg("Could not save companion identity.");
    } finally {
      setSavingCore(false);
    }
  };

  const handleCreateCharacter = async () => {
    if (!draftName.trim()) return;
    setCreating(true);
    setErrorMsg("");
    setNotice("");
    try {
      const res = await fetch(`${baseUrl}/v1/characters`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: draftName.trim(),
          mode: draftMode,
          role: draftRole.trim(),
          personality: draftPersonality.trim(),
          style: draftStyle.trim(),
          mannerisms: draftMannerisms
            .split(";")
            .map((s) => s.trim())
            .filter(Boolean),
          backstory: draftBackstory.trim(),
          voice_id: draftVoice,
          share_owner_memory: draftShareMem,
          activate: true,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.error || "Could not create character.");
      } else {
        setDraftName("");
        setDraftRole("");
        setDraftPersonality("");
        setDraftStyle("");
        setDraftMannerisms("");
        setDraftBackstory("");
        setNotice(`Created and activated ${data.character?.name || "character"}.`);
        onActiveCharacterChanged?.(data.active_character_id || null);
        setTab("characters");
        await refresh();
      }
    } catch {
      setErrorMsg("Gateway unreachable while saving character.");
    } finally {
      setCreating(false);
    }
  };

  const handleImportFile = async (file: File) => {
    setImporting(true);
    setImportBusyLabel(file.name);
    setErrorMsg("");
    setNotice("");
    try {
      let body: Record<string, unknown>;
      if (file.name.toLowerCase().endsWith(".png") || file.type === "image/png") {
        const dataUrl = await new Promise<string>((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result || ""));
          reader.onerror = () => reject(new Error("read failed"));
          reader.readAsDataURL(file);
        });
        body = { png_base64: dataUrl, activate: true };
      } else {
        const text = await file.text();
        body = { card_json: JSON.parse(text), activate: true };
      }
      const res = await fetch(`${baseUrl}/v1/characters/import`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.error || "Could not import character card.");
      } else {
        setNotice(`Imported ${data.character?.name || file.name} into ~/.jaeger/characters/.`);
        onActiveCharacterChanged?.(data.active_character_id || null);
        setTab("characters");
        await refresh();
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not read character card file.");
    } finally {
      setImporting(false);
      setImportBusyLabel("");
    }
  };

  const triggerMove = async (item: (typeof QUICK_MOVES)[number]) => {
    setPerformingMove(item.label);
    setErrorMsg("");
    try {
      const res = await fetch(`${baseUrl}/v1/avatar/perform`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ move: item.move, gesture: item.gesture, emotion: item.emotion }),
      });
      const data = await res.json();
      if (res.ok && data.ok) setNotice(`Sent pose: ${item.label}.`);
      else setErrorMsg(data.error || "Could not trigger pose.");
    } catch {
      setErrorMsg("Gateway unreachable while sending pose.");
    } finally {
      setPerformingMove("");
    }
  };

  const openRoleEditor = (role?: OfficeTeamRole) => {
    if (role) {
      setShowHireForm(false);
      if (editingRoleId === role.role_id) {
        setEditingRoleId("");
        return;
      }
      setEditingRoleId(role.role_id);
      setRoleDraft({
        role_id: role.role_id,
        title: role.title,
        mission: role.mission,
        office_zone: role.office_zone || "engineering",
        default_model: role.default_model || "",
        character_id: role.character_id || "",
        allowed_tools: (role.allowed_tools || []).join(", "),
        requires_owner_approval_for: (role.requires_owner_approval_for || []).join(", "),
        enabled: role.enabled !== false,
      });
    } else {
      setEditingRoleId("");
      setShowHireForm((v) => !v);
      setRoleDraft({
        role_id: "",
        title: "",
        mission: "",
        office_zone: "engineering",
        default_model: "",
        character_id: "",
        allowed_tools: "read_file, write_file, web_search, memory_recall",
        requires_owner_approval_for: "",
        enabled: true,
      });
    }
  };

  const updateOfficeTeam = async (
    action: NonNullable<typeof officeAction>,
    path: string,
    init: RequestInit,
    fallback: string,
    onSuccess: (data: { role?: OfficeTeamRole; deleted?: boolean }) => void,
  ) => {
    if (officeBusy) return;
    setOfficeAction(action);
    setErrorMsg("");
    setNotice("");
    try {
      const response = await fetch(`${baseUrl}/v1/agents${path}`, init);
      const data = await response.json().catch(() => null);
      if (!response.ok || !data?.ok || !Array.isArray(data.office_team)) {
        setErrorMsg(data?.error || fallback);
        return;
      }
      ++officeRevision.current;
      setOfficeTeam(data.office_team);
      onSuccess(data);
    } catch {
      setErrorMsg(fallback);
    } finally {
      setOfficeAction(null);
    }
  };

  const handleSaveRole = () => {
    const title = roleDraft.title.trim();
    if (!title) return;
    void updateOfficeTeam("save", "", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...roleDraft,
        role_id: roleDraft.role_id || undefined,
        title,
        mission: roleDraft.mission.trim(),
      }),
    }, "Could not save team member.", (data) => {
      setShowHireForm(false);
      setEditingRoleId("");
      setNotice(`Saved ${data.role?.title || title} — synced live to your Digital Office.`);
    });
  };

  const toggleRoleEnabled = (role: OfficeTeamRole, enabled: boolean) => {
    void updateOfficeTeam("toggle", "", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...role, enabled }),
    }, "Could not update team member status.", () => {
      setNotice(enabled
        ? `${role.title} is back at their desk in the Digital Office.`
        : `${role.title} is off-duty (removed from active Office desks).`);
    });
  };

  const handleDeleteRole = (role: OfficeTeamRole) => {
    void updateOfficeTeam("remove", `/${encodeURIComponent(role.role_id)}`, {
      method: "DELETE",
    }, `Could not remove ${role.title}.`, (data) => {
      setEditingRoleId("");
      setNotice(data.deleted
        ? `Removed ${role.title} from your Digital Office.`
        : `${role.title} was already removed from your Digital Office.`);
    });
  };

  const activeCard = characters.find((c) => c.character_id === activeCharId) || null;
  const activeOfficeCount = officeTeam.filter((r) => r.enabled !== false).length;

  return (
    <div className="jg-mh-page">
      {/* Hidden VRM & 2D Portrait uploaders shared across character cards */}
      <input
        ref={vrmInputRef}
        type="file"
        accept=".vrm,.glb"
        style={{ display: "none" }}
        onChange={(e) => {
          const f = e.target.files?.[0];
          const targetId = vrmTargetRef.current;
          if (f && targetId) void handleAttachVrm(targetId, f);
          e.target.value = "";
        }}
      />
      <input
        ref={portraitInputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        style={{ display: "none" }}
        onChange={(e) => {
          const f = e.target.files?.[0];
          const targetId = portraitTargetRef.current;
          if (f && targetId) void handleAttachPortrait(targetId, f);
          e.target.value = "";
        }}
      />

      {/* ── COMPACT LIQUID-GLASS HEADER ────────────────────────────────── */}
      <div className="jg-mh-header">
        <div className="jg-mh-header-left">
          <h1 className="jg-mh-title">Characters</h1>
          <StatusBadge tone="accent">
            {activeCard
              ? `${activeCard.name} · ${activeCard.mode === "roleplay" ? "In-Character" : "Companion"}`
              : `${identity.ai_name} · Default`}
          </StatusBadge>
        </div>
        <div className="jg-mh-header-right">
          <button
            type="button"
            className="jg-mh-disclosure-btn"
            onClick={() => setShowLayerGuide((v) => !v)}
          >
            <Info size={13} aria-hidden="true" />
            <span>How Layers Work</span>
            {showLayerGuide ? <ChevronDown size={12} aria-hidden="true" /> : <ChevronRight size={12} aria-hidden="true" />}
          </button>
          <button
            type="button"
            className="jg-mh-icon-btn"
            aria-label="Refresh characters and team"
            disabled={loading || officeAction !== null}
            onClick={() => void refresh()}
          >
            <RefreshCw size={14} aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* ── CLEAR 3-LAYER VISUAL EXPLAINER (FOR NON-TECH USERS) ────────── */}
      {showLayerGuide && (
        <div className="jg-mh-layers-grid">
          <div className="jg-mh-layer-card">
            <strong>1 · Your Companion ({identity.ai_name})</strong>
            <span>Your persistent AI brain — holds your memory, files, and safety rules. Rename it anything you want.</span>
          </div>
          <div className="jg-mh-layer-card">
            <strong>2 · Characters ({characters.length})</strong>
            <span>How your companion looks, sounds &amp; moves — 3D VRM avatars, voices, gestures, and V2/V3 cards.</span>
          </div>
          <div className="jg-mh-layer-card">
            <strong>3 · Digital Office Team ({activeOfficeCount})</strong>
            <span>Specialist crew sitting at desks in your Office tab — each with their own job, tools, and model.</span>
          </div>
        </div>
      )}

      {/* ── 3-TAB APPLE SEGMENTED CONTROL ──────────────────────────────── */}
      <div className="jg-mh-tabs" style={{ gridTemplateColumns: "repeat(3, minmax(0, 1fr))" }} role="tablist">
        {(
          [
            { id: "characters", label: "Characters", icon: <Users size={14} aria-hidden="true" /> },
            { id: "team", label: `Digital Office Team (${activeOfficeCount})`, icon: <Briefcase size={14} aria-hidden="true" /> },
            { id: "create", label: "Create & Import", icon: <Plus size={14} aria-hidden="true" /> },
          ] as const
        ).map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={tab === t.id}
            className={`jg-mh-tab ${tab === t.id ? "is-active" : ""}`}
            onClick={() => setTab(t.id)}
          >
            {t.icon}
            <span>{t.label}</span>
          </button>
        ))}
      </div>

      {(notice || errorMsg) && (
        <div className={`jg-mh-toast ${errorMsg ? "is-error" : "is-ok"}`} role="status">
          <span>{errorMsg || notice}</span>
          <button
            type="button"
            className="jg-btn jg-btn-sm"
            onClick={() => {
              setNotice("");
              setErrorMsg("");
            }}
          >
            Dismiss
          </button>
        </div>
      )}

      {/* ══════════════════════════════════════════════════════════════════
          TAB 1: CHARACTERS & CORE COMPANION (EDITABLE!)
         ══════════════════════════════════════════════════════════════════ */}
      {tab === "characters" && (
        <>
          {/* Layer 1: Core Companion / Droid Card */}
          <div className="jg-mh-panel">
            <div className="jg-mh-grouped-row-main">
              <div className="jg-mh-grouped-row-copy">
                <div className="jg-models-title-row">
                  <strong>{identity.ai_name}</strong>
                  <StatusBadge tone={!activeCharId ? "ok" : "default"}>
                    {!activeCharId ? "Active" : "Layer 1 · Core Companion"}
                  </StatusBadge>
                  <StatusBadge tone="default">Black-Canvas Face · Eyes &amp; Mouth</StatusBadge>
                </div>
                <span>
                  {identity.personality || "Your persistent local companion — rename or customize its voice, style, and mission."}
                </span>
              </div>
              <div className="jg-models-row-actions">
                <button
                  type="button"
                  className="jg-btn jg-btn-sm"
                  onClick={() => {
                    setCoreDraft({ ...identity });
                    setEditingCore((v) => !v);
                  }}
                >
                  <Pencil size={13} aria-hidden="true" />
                  <span>{editingCore ? "Close" : "Edit"}</span>
                </button>
                {activeCharId && (
                  <button
                    type="button"
                    className="jg-btn jg-btn-primary jg-btn-sm"
                    onClick={() => void activateCharacter(null)}
                  >
                    Use Default
                  </button>
                )}
              </div>
            </div>

            {editingCore && (
              <>
                <div className="jg-mh-divider" />
                <div className="jg-mh-picker-grid">
                  <label className="jg-mh-field">
                    <span className="jg-mh-field-label">Companion / Droid Name</span>
                    <input
                      className="jg-input"
                      value={coreDraft.ai_name}
                      onChange={(e) => setCoreDraft((d) => ({ ...d, ai_name: e.target.value }))}
                      placeholder="Name your companion…"
                    />
                  </label>
                  <label className="jg-mh-field">
                    <span className="jg-mh-field-label">Default Voice</span>
                    <select
                      className="jg-input"
                      value={coreDraft.voice_id}
                      onChange={(e) => setCoreDraft((d) => ({ ...d, voice_id: e.target.value }))}
                    >
                      {VOICE_OPTIONS.map((v) => (
                        <option key={v.id} value={v.id}>{v.label}</option>
                      ))}
                    </select>
                  </label>
                </div>
                <label className="jg-mh-field">
                  <span className="jg-mh-field-label">Personality &amp; Communication Style</span>
                  <input
                    className="jg-input"
                    value={coreDraft.personality}
                    onChange={(e) => setCoreDraft((d) => ({ ...d, personality: e.target.value }))}
                  />
                </label>
                <label className="jg-mh-field">
                  <span className="jg-mh-field-label">Core Mission</span>
                  <input
                    className="jg-input"
                    value={coreDraft.mission}
                    onChange={(e) => setCoreDraft((d) => ({ ...d, mission: e.target.value }))}
                  />
                </label>
                <div className="jg-models-row-actions">
                  <button
                    type="button"
                    className="jg-btn jg-btn-primary jg-btn-sm"
                    disabled={savingCore || !coreDraft.ai_name.trim()}
                    onClick={() => void handleSaveCore()}
                  >
                    <CheckCircle2 size={13} aria-hidden="true" />
                    <span>{savingCore ? "Saving…" : "Save Companion"}</span>
                  </button>
                </div>
              </>
            )}
          </div>

          {/* Layer 2: Active & Saved Character Cards */}
          {characters.length > 0 ? (
            <div className="jg-mh-store-grid">
              {characters.map((card) => {
                const isActive = activeCharId === card.character_id;
                const isVrm = card.avatar_kind === "vrm";
                const isEditing = editingCharId === card.character_id && charDraft !== null;
                return (
                  <div
                    key={card.character_id}
                    className="jg-mh-store-card"
                    style={
                      isActive
                        ? { borderColor: "var(--jg-accent)", gridColumn: isEditing ? "1 / -1" : undefined }
                        : isEditing
                          ? { gridColumn: "1 / -1" }
                          : undefined
                    }
                  >
                    <div>
                      <div className="jg-mh-store-card-head">
                        <div className="jg-models-title-row">
                          {card.portrait ? (
                            <img className="jg-mh-avatar-thumb" src={card.portrait} alt="" loading="lazy" />
                          ) : (
                            <span className="jg-mh-avatar-thumb" aria-hidden="true">
                              {card.name.slice(0, 1).toUpperCase()}
                            </span>
                          )}
                          <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                            <strong>{card.name}</strong>
                            <div className="jg-models-title-row">
                              <StatusBadge tone={isActive ? "ok" : isVrm ? "accent" : "default"}>
                                {isActive ? "Active" : isVrm ? "3D VRM" : card.portrait ? "2D Portrait" : "Flat Face"}
                              </StatusBadge>
                              <StatusBadge>
                                {card.mode === "roleplay" ? "In-Character" : "Companion"}
                              </StatusBadge>
                            </div>
                          </div>
                        </div>

                        <button
                          type="button"
                          className="jg-btn jg-btn-sm"
                          onClick={() => openCharEditor(card)}
                        >
                          <Pencil size={12} aria-hidden="true" />
                          <span>{isEditing ? "Cancel" : "Edit"}</span>
                        </button>
                      </div>

                      {!isEditing && (
                        <p style={{ marginTop: 8 }}>
                          {card.role || card.personality || card.style || "Custom portable character card."}
                        </p>
                      )}
                    </div>

                    {isEditing && charDraft ? (
                      <>
                        <div className="jg-mh-divider" />
                        <div className="jg-mh-picker-grid">
                          <label className="jg-mh-field">
                            <span className="jg-mh-field-label">Name</span>
                            <input
                              className="jg-input"
                              value={charDraft.name}
                              onChange={(e) => setCharDraft({ ...charDraft, name: e.target.value })}
                            />
                          </label>
                          <label className="jg-mh-field">
                            <span className="jg-mh-field-label">Speaking Mode</span>
                            <select
                              className="jg-input"
                              value={charDraft.mode}
                              onChange={(e) => setCharDraft({ ...charDraft, mode: e.target.value as "companion" | "roleplay" })}
                            >
                              <option value="companion">Companion (Your AI with this voice &amp; style)</option>
                              <option value="roleplay">In-Character (Creative roleplay persona)</option>
                            </select>
                          </label>
                          <label className="jg-mh-field">
                            <span className="jg-mh-field-label">Role / Short Tagline</span>
                            <input
                              className="jg-input"
                              value={charDraft.role}
                              onChange={(e) => setCharDraft({ ...charDraft, role: e.target.value })}
                            />
                          </label>
                          <label className="jg-mh-field">
                            <span className="jg-mh-field-label">Voice</span>
                            <select
                              className="jg-input"
                              value={charDraft.voice_id}
                              onChange={(e) => setCharDraft({ ...charDraft, voice_id: e.target.value })}
                            >
                              {VOICE_OPTIONS.map((v) => (
                                <option key={v.id} value={v.id}>{v.label}</option>
                              ))}
                            </select>
                          </label>
                        </div>

                        <label className="jg-mh-field">
                          <span className="jg-mh-field-label">Personality &amp; Instructions</span>
                          <textarea
                            className="jg-input"
                            rows={2}
                            value={charDraft.personality}
                            onChange={(e) => setCharDraft({ ...charDraft, personality: e.target.value })}
                          />
                        </label>

                        <div className="jg-mh-picker-grid">
                          <label className="jg-mh-field">
                            <span className="jg-mh-field-label">Voice Tone / Style</span>
                            <input
                              className="jg-input"
                              value={charDraft.style}
                              onChange={(e) => setCharDraft({ ...charDraft, style: e.target.value })}
                            />
                          </label>
                          <label className="jg-mh-field">
                            <span className="jg-mh-field-label">Mannerisms (separate with ;)</span>
                            <input
                              className="jg-input"
                              value={charDraft.mannerisms}
                              onChange={(e) => setCharDraft({ ...charDraft, mannerisms: e.target.value })}
                            />
                          </label>
                        </div>

                        <label className="jg-mh-field">
                          <span className="jg-mh-field-label">Backstory / Lore</span>
                          <textarea
                            className="jg-input"
                            rows={2}
                            value={charDraft.backstory}
                            onChange={(e) => setCharDraft({ ...charDraft, backstory: e.target.value })}
                          />
                        </label>

                        <label className="jg-mh-switch-row">
                          <span className="jg-mh-field-hint">Share my personal memory with {charDraft.name}</span>
                          <span className="jg-mh-switch">
                            <input
                              type="checkbox"
                              checked={charDraft.share_owner_memory}
                              onChange={(e) => setCharDraft({ ...charDraft, share_owner_memory: e.target.checked })}
                            />
                            <span className="jg-mh-switch-track" aria-hidden="true" />
                          </span>
                        </label>

                        <div className="jg-mh-store-card-foot">
                          <div className="jg-models-row-actions">
                            <button
                              type="button"
                              className="jg-btn jg-btn-sm"
                              disabled={uploadingVrmFor === card.character_id}
                              onClick={() => {
                                vrmTargetRef.current = card.character_id;
                                vrmInputRef.current?.click();
                              }}
                            >
                              <Upload size={12} aria-hidden="true" />
                              <span>
                                {uploadingVrmFor === card.character_id ? "Uploading VRM…" : "Attach 3D .vrm"}
                              </span>
                            </button>
                            <button
                              type="button"
                              className="jg-btn jg-btn-sm"
                              disabled={uploadingPortraitFor === card.character_id}
                              onClick={() => {
                                portraitTargetRef.current = card.character_id;
                                portraitInputRef.current?.click();
                              }}
                            >
                              <Upload size={12} aria-hidden="true" />
                              <span>
                                {uploadingPortraitFor === card.character_id ? "Uploading…" : "Upload 2D Portrait"}
                              </span>
                            </button>
                          </div>

                          <button
                            type="button"
                            className="jg-btn jg-btn-primary jg-btn-sm"
                            disabled={savingChar}
                            onClick={() => void saveCharEdit(card)}
                          >
                            <CheckCircle2 size={13} aria-hidden="true" />
                            <span>{savingChar ? "Saving…" : "Save Changes"}</span>
                          </button>
                        </div>
                      </>
                    ) : (
                      <>
                        <div className="jg-mh-divider" />
                        <label className="jg-mh-switch-row">
                          <span className="jg-mh-field-hint">Share my personal memory</span>
                          <span className="jg-mh-switch">
                            <input
                              type="checkbox"
                              checked={card.share_owner_memory}
                              onChange={(e) => void toggleMemoryShare(card, e.target.checked)}
                            />
                            <span className="jg-mh-switch-track" aria-hidden="true" />
                          </span>
                        </label>

                        <div className="jg-mh-store-card-foot">
                          <div className="jg-models-row-actions">
                            {!card.avatar_pack && (
                              <button
                                type="button"
                                className="jg-btn jg-btn-sm"
                                title="Promote to a canonical avatar/v1 pack so it works across Chat, Avatars, and JaegerAvatar"
                                onClick={() => void promoteToAvatarPack(card)}
                              >
                                <Sparkles size={12} aria-hidden="true" />
                                <span>Promote to Avatar</span>
                              </button>
                            )}
                            <button
                              type="button"
                              className="jg-btn jg-btn-sm"
                              title="Export as portable Character Card V3 JSON"
                              onClick={() => void exportCard(card)}
                            >
                              <Download size={12} aria-hidden="true" />
                            </button>
                            {card.source !== "vrm_pack" && card.source !== "avatar_pack" && (
                              <button
                                type="button"
                                className="jg-btn jg-btn-sm"
                                title="Delete character card"
                                onClick={() => void deleteCharacter(card)}
                              >
                                <Trash2 size={12} aria-hidden="true" />
                              </button>
                            )}
                          </div>
                          <button
                            type="button"
                            className={`jg-btn jg-btn-sm ${isActive ? "" : "jg-btn-primary"}`}
                            onClick={() => void activateCharacter(isActive ? null : card.character_id)}
                          >
                            {isActive ? "Deactivate" : "Activate"}
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                );
              })}
            </div>
          ) : (
            <EmptyState
              title="No custom characters yet"
              description="Create your own companion persona or import any standard V2/V3 Character Card (PNG or JSON)."
            />
          )}

          {/* Classic / Starter Character Library (preserved & customizable!) */}
          {starterPresets.length > 0 && (
            <div className="jg-mh-footer-bar">
              <div className="jg-mh-grouped-row-copy">
                <strong>Starter Character Cards ({starterPresets.length})</strong>
                <span>Classic personas &amp; portraits you can add to your library and customize.</span>
              </div>
              <button
                type="button"
                className="jg-mh-disclosure-btn"
                onClick={() => setShowStarters((v) => !v)}
              >
                <span>{showStarters ? "Hide Starters" : "Browse Starters"}</span>
                {showStarters ? <ChevronDown size={13} aria-hidden="true" /> : <ChevronRight size={13} aria-hidden="true" />}
              </button>
            </div>
          )}

          {showStarters && starterPresets.length > 0 && (
            <div className="jg-mh-store-grid">
              {starterPresets.map((preset) => (
                <div key={preset.character_id} className="jg-mh-store-card">
                  <div className="jg-mh-store-card-head">
                    <div className="jg-models-title-row">
                      {preset.portrait ? (
                        <img className="jg-mh-avatar-thumb" src={preset.portrait} alt="" loading="lazy" />
                      ) : (
                        <span className="jg-mh-avatar-thumb" aria-hidden="true">
                          {preset.name.slice(0, 1)}
                        </span>
                      )}
                      <strong>{preset.name}</strong>
                    </div>
                  </div>
                  <p style={{ marginTop: 6 }}>{preset.style.slice(0, 130)}…</p>
                  <div className="jg-mh-store-card-foot">
                    <span className="jg-mh-field-hint">Voice: {preset.voice_id || "default"}</span>
                    <button
                      type="button"
                      className="jg-btn jg-btn-sm"
                      aria-label={`Add & Use ${preset.name}`}
                      onClick={() => void addStarterCard(preset, true)}
                    >
                      Add &amp; Use
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Live 3D Avatar Gesture Tester */}
          <div className="jg-mh-footer-bar">
            <div className="jg-mh-grouped-row-copy">
              <strong>Live 3D Avatar Gestures</strong>
              <span>Test animations on your active avatar (also works naturally in Chat).</span>
            </div>
            <div className="jg-mh-pill-group">
              {QUICK_MOVES.map((m) => (
                <button
                  key={m.label}
                  type="button"
                  className="jg-btn jg-btn-sm"
                  disabled={performingMove === m.label}
                  onClick={() => void triggerMove(m)}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>
        </>
      )}

      {/* ══════════════════════════════════════════════════════════════════
          TAB 2: DIGITAL OFFICE TEAM BUILDER (LIVE SYNC TO OFFICE TAB!)
         ══════════════════════════════════════════════════════════════════ */}
      {tab === "team" && (
        <>
          <div className="jg-mh-panel">
            <div className="jg-mh-grouped-row-main">
              <div className="jg-mh-grouped-row-copy">
                <strong>Build Your Digital Office Team</strong>
                <span>
                  Every worker here sits at a desk in your Digital Office. Hire new specialists, edit their job &amp; model, or link a Character Card for their voice and style.
                </span>
              </div>
              <div className="jg-models-row-actions">
                {onOpenOffice && (
                  <button type="button" className="jg-btn jg-btn-sm" onClick={onOpenOffice}>
                    <Building2 size={13} aria-hidden="true" />
                    <span>Open Office</span>
                  </button>
                )}
                <button
                  type="button"
                  className="jg-btn jg-btn-primary jg-btn-sm"
                  disabled={officeBusy}
                  onClick={() => openRoleEditor()}
                >
                  <Plus size={13} aria-hidden="true" />
                  <span>{showHireForm ? "Cancel" : "Hire Team Member"}</span>
                </button>
              </div>
            </div>

            {showHireForm && (
              <fieldset className="jg-mh-office-editor" disabled={officeBusy} aria-label="New team member">
                <div className="jg-mh-divider" />
                <div className="jg-mh-picker-grid">
                  <label className="jg-mh-field">
                    <span className="jg-mh-field-label">Role / Job Title</span>
                    <input
                      className="jg-input"
                      value={roleDraft.title}
                      onChange={(e) => setRoleDraft({ ...roleDraft, title: e.target.value })}
                      placeholder="e.g. Security Auditor, Robotics Operator, Growth Lead"
                    />
                  </label>
                  <label className="jg-mh-field">
                    <span className="jg-mh-field-label">Digital Office Desk Zone</span>
                    <select
                      className="jg-input"
                      value={roleDraft.office_zone}
                      onChange={(e) => setRoleDraft({ ...roleDraft, office_zone: e.target.value })}
                    >
                      {OFFICE_ZONES.map((z) => (
                        <option key={z.id} value={z.id}>{z.label}</option>
                      ))}
                    </select>
                  </label>
                  <label className="jg-mh-field">
                    <span className="jg-mh-field-label">Preferred Model (Optional)</span>
                    <select
                      className="jg-input"
                      value={roleDraft.default_model}
                      onChange={(e) => setRoleDraft({ ...roleDraft, default_model: e.target.value })}
                    >
                      <option value="">Auto (use main / Smart Auto)</option>
                      {models.map((m) => (
                        <option key={m.id} value={m.id}>{m.id}</option>
                      ))}
                    </select>
                  </label>
                  <label className="jg-mh-field">
                    <span className="jg-mh-field-label">Character Persona (Optional)</span>
                    <select
                      className="jg-input"
                      value={roleDraft.character_id}
                      onChange={(e) => setRoleDraft({ ...roleDraft, character_id: e.target.value })}
                    >
                      <option value="">None (neutral professional)</option>
                      {characters.map((c) => (
                        <option key={c.character_id} value={c.character_id}>{c.name}</option>
                      ))}
                    </select>
                  </label>
                </div>
                <label className="jg-mh-field">
                  <span className="jg-mh-field-label">Mission / Responsibilities</span>
                  <textarea
                    className="jg-input"
                    rows={2}
                    value={roleDraft.mission}
                    onChange={(e) => setRoleDraft({ ...roleDraft, mission: e.target.value })}
                    placeholder="What does this worker own in your Digital Office?"
                  />
                </label>
                <div className="jg-mh-picker-grid">
                  <label className="jg-mh-field">
                    <span className="jg-mh-field-label">Allowed Tools (comma separated)</span>
                    <input
                      className="jg-input"
                      value={roleDraft.allowed_tools}
                      onChange={(e) => setRoleDraft({ ...roleDraft, allowed_tools: e.target.value })}
                    />
                  </label>
                  <label className="jg-mh-field">
                    <span className="jg-mh-field-label">Requires Your Approval For (comma separated)</span>
                    <input
                      className="jg-input"
                      value={roleDraft.requires_owner_approval_for}
                      onChange={(e) => setRoleDraft({ ...roleDraft, requires_owner_approval_for: e.target.value })}
                      placeholder="e.g. send_email, deploy_prod, spend_money"
                    />
                  </label>
                </div>
                <div className="jg-models-row-actions">
                  <button
                    type="button"
                    className="jg-btn jg-btn-primary jg-btn-sm"
                    disabled={!roleDraft.title.trim()}
                    onClick={() => void handleSaveRole()}
                  >
                    <CheckCircle2 size={13} aria-hidden="true" />
                    <span>{savingRole ? "Adding…" : "Add to Digital Office"}</span>
                  </button>
                </div>
              </fieldset>
            )}
          </div>

          <div className="jg-mh-store-grid">
            {officeTeam.map((role) => {
              const isEditing = editingRoleId === role.role_id;
              return (
                <div
                  key={role.role_id}
                  className="jg-mh-store-card"
                  style={isEditing ? { gridColumn: "1 / -1", borderColor: "var(--jg-accent)" } : { opacity: role.enabled === false ? 0.62 : 1 }}
                >
                  <div>
                    <div className="jg-mh-store-card-head">
                      <div>
                        <strong>{role.title}</strong>
                        <div className="jg-models-title-row" style={{ marginTop: 4 }}>
                          <StatusBadge tone={role.enabled === false ? "default" : "accent"}>
                            {zoneLabel(role.office_zone || "research")}
                          </StatusBadge>
                          {role.character_id && (
                            <StatusBadge tone="ok">Persona: {role.character_id}</StatusBadge>
                          )}
                        </div>
                      </div>
                      <button
                        type="button"
                        className="jg-btn jg-btn-sm"
                        disabled={officeBusy}
                        onClick={() => openRoleEditor(role)}
                      >
                        <Pencil size={12} aria-hidden="true" />
                        <span>{isEditing ? "Cancel" : "Edit"}</span>
                      </button>
                    </div>
                    {!isEditing && <p style={{ marginTop: 8 }}>{role.mission}</p>}
                  </div>

                  {isEditing ? (
                    <fieldset className="jg-mh-office-editor" disabled={officeBusy} aria-label={`Edit ${role.title}`}>
                      <div className="jg-mh-divider" />
                      <div className="jg-mh-picker-grid">
                        <label className="jg-mh-field">
                          <span className="jg-mh-field-label">Job Title</span>
                          <input
                            className="jg-input"
                            value={roleDraft.title}
                            onChange={(e) => setRoleDraft({ ...roleDraft, title: e.target.value })}
                          />
                        </label>
                        <label className="jg-mh-field">
                          <span className="jg-mh-field-label">Digital Office Desk Zone</span>
                          <select
                            className="jg-input"
                            value={roleDraft.office_zone}
                            onChange={(e) => setRoleDraft({ ...roleDraft, office_zone: e.target.value })}
                          >
                            {OFFICE_ZONES.map((z) => (
                              <option key={z.id} value={z.id}>{z.label}</option>
                            ))}
                          </select>
                        </label>
                        <label className="jg-mh-field">
                          <span className="jg-mh-field-label">Preferred Model</span>
                          <select
                            className="jg-input"
                            value={roleDraft.default_model}
                            onChange={(e) => setRoleDraft({ ...roleDraft, default_model: e.target.value })}
                          >
                            <option value="">Auto (main / Smart Auto)</option>
                            {roleDraft.default_model && !models.some((m) => m.id === roleDraft.default_model) && (
                              <option value={roleDraft.default_model}>{roleDraft.default_model}</option>
                            )}
                            {models.map((m) => (
                              <option key={m.id} value={m.id}>{m.id}</option>
                            ))}
                          </select>
                        </label>
                        <label className="jg-mh-field">
                          <span className="jg-mh-field-label">Linked Character Card</span>
                          <select
                            className="jg-input"
                            value={roleDraft.character_id}
                            onChange={(e) => setRoleDraft({ ...roleDraft, character_id: e.target.value })}
                          >
                            <option value="">None (neutral professional)</option>
                            {characters.map((c) => (
                              <option key={c.character_id} value={c.character_id}>{c.name}</option>
                            ))}
                          </select>
                        </label>
                      </div>
                      <label className="jg-mh-field">
                        <span className="jg-mh-field-label">Mission</span>
                        <textarea
                          className="jg-input"
                          rows={2}
                          value={roleDraft.mission}
                          onChange={(e) => setRoleDraft({ ...roleDraft, mission: e.target.value })}
                        />
                      </label>
                      <div className="jg-mh-picker-grid">
                        <label className="jg-mh-field">
                          <span className="jg-mh-field-label">Allowed Tools</span>
                          <input
                            className="jg-input"
                            value={roleDraft.allowed_tools}
                            onChange={(e) => setRoleDraft({ ...roleDraft, allowed_tools: e.target.value })}
                          />
                        </label>
                        <label className="jg-mh-field">
                          <span className="jg-mh-field-label">Requires Owner Approval For</span>
                          <input
                            className="jg-input"
                            value={roleDraft.requires_owner_approval_for}
                            onChange={(e) => setRoleDraft({ ...roleDraft, requires_owner_approval_for: e.target.value })}
                          />
                        </label>
                      </div>
                      <div className="jg-mh-store-card-foot">
                        <button
                          type="button"
                          className="jg-btn jg-btn-sm"
                          onClick={() => void handleDeleteRole(role)}
                        >
                          <Trash2 size={12} aria-hidden="true" />
                          <span>Remove</span>
                        </button>
                        <button
                          type="button"
                          className="jg-btn jg-btn-primary jg-btn-sm"
                          disabled={!roleDraft.title.trim()}
                          onClick={() => void handleSaveRole()}
                        >
                          <CheckCircle2 size={13} aria-hidden="true" />
                          <span>{savingRole ? "Saving…" : "Save to Office"}</span>
                        </button>
                      </div>
                    </fieldset>
                  ) : (
                    <>
                      <div className="jg-mh-divider" />
                      <div className="jg-mh-store-card-foot">
                        <span className="jg-models-meta-line">
                          <span>{role.default_model || "Auto model"}</span>
                          <span>·</span>
                          <span>{(role.allowed_tools || []).length} tools</span>
                        </span>
                        <label className="jg-mh-switch-row" style={{ gap: 8 }}>
                          <span className="jg-mh-field-hint">{role.enabled === false ? "Off-Duty" : "On-Desk"}</span>
                          <span className="jg-mh-switch">
                            <input
                              type="checkbox"
                              disabled={officeBusy}
                              checked={role.enabled !== false}
                              onChange={(e) => void toggleRoleEnabled(role, e.target.checked)}
                            />
                            <span className="jg-mh-switch-track" aria-hidden="true" />
                          </span>
                        </label>
                      </div>
                    </>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}

      {/* ══════════════════════════════════════════════════════════════════
          TAB 3: CREATE OR IMPORT V2/V3 CHARACTER CARDS
         ══════════════════════════════════════════════════════════════════ */}
      {tab === "create" && (
        <>
          <div className="jg-mh-panel">
            <div className="jg-mh-grouped-row-main">
              <div className="jg-mh-grouped-row-copy">
                <strong>Import Standard Character Card (V2 / V3)</strong>
                <span>
                  Import any <code>.png</code> or <code>.json</code> Character Card (SillyTavern / CCv2 / CCv3) — stored 100% locally in <code>~/.jaeger/characters/</code>.
                </span>
              </div>
              <div>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".png,.json,application/json,image/png"
                  style={{ display: "none" }}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void handleImportFile(f);
                    e.target.value = "";
                  }}
                />
                <button
                  type="button"
                  className="jg-btn jg-btn-primary"
                  disabled={importing}
                  onClick={() => fileInputRef.current?.click()}
                >
                  <Upload size={14} aria-hidden="true" />
                  <span>{importing ? `Importing ${importBusyLabel}…` : "Choose PNG / JSON Card"}</span>
                </button>
              </div>
            </div>
          </div>

          <div className="jg-mh-panel">
            <div className="jg-mh-grouped-row-copy">
              <strong>Create a Character</strong>
              <span>Build a custom Companion or In-Character persona owned locally on your Mac.</span>
            </div>

            <div className="jg-mh-picker-grid">
              <label className="jg-mh-field">
                <span className="jg-mh-field-label">Name</span>
                <input
                  className="jg-input"
                  value={draftName}
                  onChange={(e) => setDraftName(e.target.value)}
                  placeholder="e.g. Nova, Mochi, Jarvis…"
                />
              </label>

              <label className="jg-mh-field">
                <span className="jg-mh-field-label">Mode</span>
                <select
                  className="jg-input"
                  value={draftMode}
                  onChange={(e) => setDraftMode(e.target.value as "companion" | "roleplay")}
                >
                  <option value="companion">Companion (Everyday AI &amp; Droid)</option>
                  <option value="roleplay">In-Character (Creative Roleplay)</option>
                </select>
              </label>

              <label className="jg-mh-field">
                <span className="jg-mh-field-label">Role / Tagline</span>
                <input
                  className="jg-input"
                  value={draftRole}
                  onChange={(e) => setDraftRole(e.target.value)}
                  placeholder="e.g. Calm workshop co-pilot, energetic stage singer…"
                />
              </label>

              <label className="jg-mh-field">
                <span className="jg-mh-field-label">Voice</span>
                <select
                  className="jg-input"
                  value={draftVoice}
                  onChange={(e) => setDraftVoice(e.target.value)}
                >
                  {VOICE_OPTIONS.map((v) => (
                    <option key={v.id} value={v.id}>{v.label}</option>
                  ))}
                </select>
              </label>
            </div>

            <label className="jg-mh-field">
              <span className="jg-mh-field-label">Personality &amp; Instructions</span>
              <textarea
                className="jg-input"
                rows={2}
                value={draftPersonality}
                onChange={(e) => setDraftPersonality(e.target.value)}
                placeholder="Describe how they think, speak, and treat you…"
              />
            </label>

            <div className="jg-mh-picker-grid">
              <label className="jg-mh-field">
                <span className="jg-mh-field-label">Voice Tone / Style (Optional)</span>
                <input
                  className="jg-input"
                  value={draftStyle}
                  onChange={(e) => setDraftStyle(e.target.value)}
                  placeholder="e.g. Warm, dry wit, concise…"
                />
              </label>

              <label className="jg-mh-field">
                <span className="jg-mh-field-label">Mannerisms (Optional, separate with ;)</span>
                <input
                  className="jg-input"
                  value={draftMannerisms}
                  onChange={(e) => setDraftMannerisms(e.target.value)}
                  placeholder="e.g. Waves when greeting; celebrates finished builds"
                />
              </label>
            </div>

            <label className="jg-mh-field">
              <span className="jg-mh-field-label">Backstory / Lore (Optional)</span>
              <textarea
                className="jg-input"
                rows={2}
                value={draftBackstory}
                onChange={(e) => setDraftBackstory(e.target.value)}
                placeholder="Background details this character remembers about themselves…"
              />
            </label>

            <label className="jg-mh-switch-row">
              <div className="jg-mh-switch-copy">
                <strong>Share my personal memory with this character</strong>
                <span>Turn off to keep this character&apos;s conversations separate from your personal facts.</span>
              </div>
              <span className="jg-mh-switch">
                <input
                  type="checkbox"
                  checked={draftShareMem}
                  onChange={(e) => setDraftShareMem(e.target.checked)}
                />
                <span className="jg-mh-switch-track" aria-hidden="true" />
              </span>
            </label>

            <div className="jg-models-row-actions">
              <button
                type="button"
                className="jg-btn jg-btn-primary"
                disabled={creating || !draftName.trim()}
                onClick={() => void handleCreateCharacter()}
              >
                <CheckCircle2 size={14} aria-hidden="true" />
                <span>{creating ? "Creating…" : "Create & Activate"}</span>
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
