import type { AvatarAction } from '../avatarDriver.ts';

// A local rehearsal. Cue times follow the audio clock and scale to the actual TTS take.
export const presenterScript = "Look at this little robot. Three boxes, one camera, and exactly one job. Put the red block in the right box. Easy, right? Watch that claw. It missed! Now check the replay. The camera saw red, but the shadow moved first. So we changed one thing. We moved the light. And this time? Nailed it.";
const example: [number, string, string?, string?][] = [
  [0, 'joy', 'wave'],
  [1.7, 'excited', 'nod'],
  [3.4, 'thinking', 'tilt'],
  [4.83, 'joy', undefined, 'point'],
  [6.9, 'smug', 'wink'],
  [7.8, 'confused', 'tilt'],
  [8.95, 'surprised', 'gasp'],
  [9.9, 'thinking', 'shake'],
  [11.1, 'neutral', 'nod'],
  [12.52, 'confused', 'shrug'],
  [13.88, 'joy', 'tilt'],
  [15.25, 'excited', 'nod'],
  [16.55, 'surprised', 'tilt'],
  [17.43, 'joy', 'bounce'],
];
// Head and torso targets, in rig units. Lead the hand toward the demo, then
// come back to camera on the questions. The rig handles joint follow-through.
const beats: [number, number, number, number][] = [
  // time, yaw, pitch, roll
  [0, .12, -.12, -.24], [.52, -.38, .17, .24], [1.04, -.63, -.24, -.13],
  [1.56, .16, .16, -.29], [2.04, -.32, -.16, .15], [2.56, -.65, .05, .29],
  [3.06, .13, -.19, -.16], [3.62, -.2, .24, -.24], [4.28, .23, -.13, .15],
  [4.83, -.52, .14, .22], [5.42, -.78, -.26, -.14], [6.06, -.11, .14, -.32],
  [6.54, -.52, -.14, .1], [7.05, .19, .22, .33], [7.58, -.16, -.13, -.13],
  [8.08, -.67, .05, -.28], [8.61, -.84, -.25, .19], [8.94, .12, .24, -.13],
  [9.43, -.46, -.23, .3], [9.94, -.1, .13, -.19], [10.51, -.74, -.16, -.21],
  [11.09, -.21, .17, .25], [11.64, .15, -.15, -.17], [12.14, -.59, .13, -.27],
  [12.74, -.73, -.22, .15], [13.27, .12, .13, .3], [13.8, -.22, -.14, -.21],
  [14.31, .27, .19, .13], [14.89, -.29, -.16, .27], [15.42, -.72, .28, -.27],
  [16.07, -.42, -.22, .18], [16.59, .2, .13, -.26], [17.08, -.64, -.18, .14],
  [17.49, -.31, .28, -.24], [17.91, .19, -.14, .18], [18.5, -.16, .18, -.18],
];

export function rehearsalCue(seconds: number, duration: number): AvatarAction {
  const clock = duration > 0 ? seconds * 18.5 / duration : 0;
  let i = 0;
  while (i+1 < example.length && example[i+1][0] <= clock) i++;
  const [,emotion,gesture,move] = example[i];
  let j = 0;
  while (j+2 < beats.length && beats[j+1][0] <= clock) j++;
  const a = beats[j], b = beats[j+1];
  const t = Math.max(0, Math.min(1, (clock-a[0]) / (b[0]-a[0])));
  const mix = (k: number) => a[k] + (b[k]-a[k]) * t * t * (3-2*t);
  return { id: -1-i, emotion, gesture, move, pose: { yaw: mix(1), pitch: mix(2), roll: mix(3) } };
}
