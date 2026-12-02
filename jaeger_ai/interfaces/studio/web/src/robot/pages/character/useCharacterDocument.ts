/** Character drafts, revision conflicts and persistence; independent of the panel layout. */
import { useEffect, useState } from "react";
import { said } from "../../api";
import {
  loadDocument,
  saveDocument,
  type Document,
  type DocumentReply,
} from "./character";

export function useCharacterDocument(pack: string, refresh: () => void) {
  const [loaded, setLoaded] = useState<DocumentReply>(),
    [draft, setDraft] = useState<Document>();
  const [profile, setProfile] = useState(""),
    [look, setLook] = useState("");
  const [message, setMessage] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const cacheKey = `character-draft:${pack}`;
  const discard = () => {
    try {
      sessionStorage.removeItem(cacheKey);
    } catch {
      /* private browsing */
    }
  };
  const accept = (r: DocumentReply) => {
    setLoaded(r);
    setDraft(r.document);
    discard();
  };
  const reload = async () => {
    setError("");
    setMessage("");
    try {
      accept(await loadDocument(pack));
    } catch (e) {
      setError(said(e));
    }
  };
  useEffect(() => {
    let live = true;
    loadDocument(pack).then(
      (r) => {
        if (!live) return;
        setLoaded(r);
        setDraft(r.document);
        try {
          const cache = JSON.parse(sessionStorage.getItem(cacheKey) || "null");
          if (
            cache?.base?.document?.avatar === r.document.avatar &&
            cache?.draft?.profiles &&
            cache.draft.representations
          ) {
            setLoaded(cache.base);
            setDraft(cache.draft);
            setMessage("Restored your unsaved character edits.");
            if (cache.base.revision !== r.revision)
              setError(
                "The saved pack changed while you were away. Reload to use the newer version before saving.",
              );
          }
        } catch {
          /* missing or obsolete draft */
        }
      },
      (e) => {
        if (live) setError(said(e));
      },
    );
    return () => {
      live = false;
    };
  }, [pack, cacheKey]);
  useEffect(() => {
    if (!draft) return;
    if (!(profile in draft.profiles)) setProfile(draft.default_profile ?? "");
    if (!(look in draft.representations))
      setLook(draft.default_representation ?? "");
  }, [draft, profile, look]);
  const dirty =
    !!draft && JSON.stringify(draft) !== JSON.stringify(loaded?.document);
  useEffect(() => {
    if (!loaded || !draft) return;
    try {
      if (dirty)
        sessionStorage.setItem(
          cacheKey,
          JSON.stringify({ base: loaded, draft }),
        );
      else sessionStorage.removeItem(cacheKey);
    } catch {
      /* storage may be unavailable */
    }
  }, [cacheKey, dirty, loaded, draft]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (dirty) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setMessage("");
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(said(e));
    } finally {
      setBusy(false);
    }
  };
  const save = () =>
    run(async () => {
      if (!draft || !loaded) return;
      accept(await saveDocument(pack, draft, loaded.revision));
      refresh();
      setMessage(
        "Character saved. A backup of the previous pack was kept. Activate the avatar to use the saved character and appearance live.",
      );
    });
  return {
    loaded,
    draft,
    setDraft,
    profile,
    setProfile,
    look,
    setLook,
    message,
    setMessage,
    error,
    busy,
    dirty,
    reload,
    save,
    run,
    discard,
  };
}
