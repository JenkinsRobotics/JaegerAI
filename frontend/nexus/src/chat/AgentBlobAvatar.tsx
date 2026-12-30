import { useId } from 'react';

type BlobShape = 'wavy' | 'clover' | 'pillrect' | 'circle';
type EyeStyle = 'dots' | 'slots' | 'sleep';

interface BlobPreset {
  shape: BlobShape;
  fill: string;
  eyes: EyeStyle;
  darkEyes: boolean;
}

const KNOWN_BLOBS: Record<string, BlobPreset> = {
  hermes:               { shape: 'wavy',     fill: '#525866', eyes: 'slots', darkEyes: false },
  'jaeger-bot':         { shape: 'wavy',     fill: '#70c8f8', eyes: 'dots',  darkEyes: true },
  alpha:                { shape: 'wavy',     fill: '#70c8f8', eyes: 'dots',  darkEyes: true },
  caliper:              { shape: 'circle',   fill: '#5570f1', eyes: 'dots',  darkEyes: false },
  relay:                { shape: 'wavy',     fill: '#f58a3c', eyes: 'slots', darkEyes: true },
  vector:               { shape: 'pillrect', fill: '#9162f6', eyes: 'dots',  darkEyes: true },
  systems_principal:    { shape: 'pillrect', fill: '#9162f6', eyes: 'dots',  darkEyes: true },
  rivet:                { shape: 'pillrect', fill: '#a3e635', eyes: 'slots', darkEyes: true },
  argus:                { shape: 'circle',   fill: '#6ce0a0', eyes: 'sleep', darkEyes: true },
  reliability_auditor:  { shape: 'circle',   fill: '#6ce0a0', eyes: 'sleep', darkEyes: true },
  folio:                { shape: 'circle',   fill: '#e47be6', eyes: 'sleep', darkEyes: true },
  research_strategist:  { shape: 'circle',   fill: '#e47be6', eyes: 'sleep', darkEyes: true },
  lumen:                { shape: 'clover',   fill: '#f2706b', eyes: 'dots',  darkEyes: true },
  vale:                 { shape: 'wavy',     fill: '#d978f5', eyes: 'dots',  darkEyes: true },
};

const FALLBACK_PALETTE: ReadonlyArray<BlobPreset> = [
  { shape: 'wavy',     fill: '#70c8f8', eyes: 'dots',  darkEyes: true },
  { shape: 'circle',   fill: '#5570f1', eyes: 'dots',  darkEyes: false },
  { shape: 'wavy',     fill: '#f58a3c', eyes: 'slots', darkEyes: true },
  { shape: 'pillrect', fill: '#9162f6', eyes: 'dots',  darkEyes: true },
  { shape: 'circle',   fill: '#6ce0a0', eyes: 'sleep', darkEyes: true },
  { shape: 'clover',   fill: '#f2706b', eyes: 'dots',  darkEyes: true },
  { shape: 'circle',   fill: '#e47be6', eyes: 'sleep', darkEyes: true },
  { shape: 'pillrect', fill: '#a3e635', eyes: 'slots', darkEyes: true },
];

function hashKey(key: string): number {
  let h = 0;
  for (let i = 0; i < key.length; i++) {
    h = ((h << 5) - h + key.charCodeAt(i)) | 0;
  }
  return Math.abs(h);
}

export function AgentBlobAvatar({
  agentId,
  name,
  isPrimary = false,
  size = 30,
}: {
  agentId?: string | null;
  name?: string | null;
  isPrimary?: boolean;
  size?: number;
}) {
  const gradId = useId();
  const rawKey = (agentId || name || 'jaeger').trim().toLowerCase();
  const baseToken = rawKey.split(/[\s·_-]+/)[0] || rawKey;

  if (isPrimary || rawKey === 'jaeger' || rawKey === 'ares' || rawKey === 'default') {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 36 36"
        fill="none"
        aria-hidden="true"
        className="nx-agent-blob-svg"
        style={{ flexShrink: 0 }}
      >
        <defs>
          <radialGradient id={gradId} cx="35%" cy="28%" r="72%">
            <stop offset="0%" stopColor="#fbbf24" />
            <stop offset="45%" stopColor="#dc2626" />
            <stop offset="100%" stopColor="#31102f" />
          </radialGradient>
        </defs>
        <circle cx="18" cy="18" r="15" fill={`url(#${gradId})`} />
        <path
          d="M20.2 11.5v8.2c0 2.7-1.6 4.3-4.1 4.3-1.6 0-2.8-.7-3.4-1.8l1.9-1.2c.3.6.8 1 1.5 1 1.1 0 1.7-.7 1.7-2v-8.5h2.4z"
          fill="#ffffff"
        />
      </svg>
    );
  }

  const preset =
    KNOWN_BLOBS[rawKey] ??
    KNOWN_BLOBS[baseToken] ??
    FALLBACK_PALETTE[hashKey(rawKey) % FALLBACK_PALETTE.length];

  const eyeColor = preset.darkEyes ? '#10131c' : '#f8fafc';

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 36 36"
      fill="none"
      aria-hidden="true"
      className="nx-agent-blob-svg"
      style={{ flexShrink: 0 }}
    >
      {preset.shape === 'wavy' ? (
        <path
          d="M18 3C24 3 32 6.5 33 14.5C34 21 31.5 29.5 25 32.5C18.5 35 9.5 33 5.5 27C2 21.5 3.5 11.5 8.5 6.5C11.5 3.8 14.5 3 18 3Z"
          fill={preset.fill}
        />
      ) : preset.shape === 'clover' ? (
        <path
          d="M18 3.5C22.5 3.5 25.5 7 25.5 11C29.5 12 33 15.5 33 20.5C33 26.5 28 31.5 22 31.5C20.5 31.5 19 31 18 30.2C17 31 15.5 31.5 14 31.5C8 31.5 3 26.5 3 20.5C3 15.5 6.5 12 10.5 11C10.5 7 13.5 3.5 18 3.5Z"
          fill={preset.fill}
        />
      ) : preset.shape === 'pillrect' ? (
        <rect x="3" y="6" width="30" height="24" rx="8" fill={preset.fill} />
      ) : (
        <circle cx="18" cy="18" r="14.5" fill={preset.fill} />
      )}
      {preset.eyes === 'slots' ? (
        <>
          <rect x="13" y="16" width="2.6" height="5.5" rx="1.3" fill={eyeColor} />
          <rect x="20.4" y="16" width="2.6" height="5.5" rx="1.3" fill={eyeColor} />
        </>
      ) : preset.eyes === 'sleep' ? (
        <>
          <rect x="12.5" y="18" width="3.5" height="1.8" rx="0.9" fill={eyeColor} />
          <rect x="20" y="18" width="3.5" height="1.8" rx="0.9" fill={eyeColor} />
        </>
      ) : (
        <>
          <circle cx="14.2" cy="18.5" r="1.8" fill={eyeColor} />
          <circle cx="21.8" cy="18.5" r="1.8" fill={eyeColor} />
        </>
      )}
    </svg>
  );
}

export function GroupClusterAvatar({
  memberCount = 2,
  size = 30,
}: {
  memberCount?: number;
  size?: number;
}) {
  if (memberCount >= 3) {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 36 36"
        fill="none"
        aria-hidden="true"
        className="nx-agent-blob-svg"
        style={{ flexShrink: 0 }}
      >
        <circle cx="12" cy="12" r="9" fill="#f2706b" />
        <circle cx="24" cy="12" r="9" fill="#70c8f8" />
        <circle cx="12" cy="24" r="9" fill="#c084fc" />
        <circle cx="24" cy="24" r="9" fill="#e47be6" />
        <circle cx="10" cy="12" r="1.1" fill="#10131c" />
        <circle cx="14" cy="12" r="1.1" fill="#10131c" />
        <circle cx="22" cy="12" r="1.1" fill="#10131c" />
        <circle cx="26" cy="12" r="1.1" fill="#10131c" />
        <circle cx="10" cy="24" r="1.1" fill="#10131c" />
        <circle cx="14" cy="24" r="1.1" fill="#10131c" />
        <circle cx="22" cy="24" r="1.1" fill="#10131c" />
        <circle cx="26" cy="24" r="1.1" fill="#10131c" />
      </svg>
    );
  }

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 36 36"
      fill="none"
      aria-hidden="true"
      className="nx-agent-blob-svg"
      style={{ flexShrink: 0 }}
    >
      <rect x="2" y="3" width="21" height="21" rx="8" fill="#525866" />
      <rect x="9.5" y="11" width="1.8" height="4.2" rx="0.9" fill="#ffffff" />
      <rect x="14.2" y="11" width="1.8" height="4.2" rx="0.9" fill="#ffffff" />
      <rect x="13" y="13" width="21" height="21" rx="8" fill="#70c8f8" />
      <circle cx="21" cy="23.5" r="1.5" fill="#10131c" />
      <circle cx="26.5" cy="23.5" r="1.5" fill="#10131c" />
    </svg>
  );
}
