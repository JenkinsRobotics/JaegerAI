/** Agent identity uses pack-owned portraits, independent of application branding. */
import { useEffect, useState } from "react";
import type { AvatarSettings } from "./Avatar";

type Props = { name: string; avatar?: AvatarSettings; pack?: string };

export function AgentIcon(props: Props) {
  const { avatar, pack } = props;
  return <Portrait key={[pack, avatar?.pack, avatar?.library_dir, avatar?.representation, avatar?.accent].join("|")} {...props} />;
}

function Portrait({ name, avatar, pack }: Props) {
  const selected = pack || avatar?.pack;
  const [portraitLoaded, setPortraitLoaded] = useState(false);
  const [portraitFailed, setPortraitFailed] = useState(false);
  const [frameLoaded, setFrameLoaded] = useState(false);
  const [stamp, setStamp] = useState(0);
  const current = !pack && !!avatar;
  useEffect(() => {
    if (!current || !avatar?.enabled) return;
    // Reuse an existing output frame; an icon never starts its own renderer.
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") setStamp(Date.now());
    }, 10000);
    return () => clearInterval(timer);
  }, [current, avatar?.enabled]);
  const initials = name.trim().split(/\s+/).slice(0, 2).map(word => Array.from(word)[0]).join("").toUpperCase() || "A";
  return <span className="agent-profile-icon" role="img" aria-label={`${name || "Agent"} profile image`}>
    <span aria-hidden="true">{initials}</span>
    {selected && !portraitFailed && <img src={`/packs/${encodeURIComponent(selected)}/card`} alt=""
      className={portraitLoaded && !frameLoaded ? "is-loaded" : ""}
      onLoad={() => setPortraitLoaded(true)} onError={() => setPortraitFailed(true)} />}
    {current && <img src={`/api/avatar/icon.png?t=${stamp}`} alt="" className={frameLoaded ? "is-loaded" : ""}
      onLoad={() => setFrameLoaded(true)} onError={() => setFrameLoaded(false)} />}
  </span>;
}
