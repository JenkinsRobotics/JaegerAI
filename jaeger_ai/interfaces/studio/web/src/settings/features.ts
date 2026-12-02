// What the About page says Jaeger AI does. Only list a feature as Available when it works in this build.
export type Feature = { status: 'Welcome' | 'Available' | 'Coming soon'; title: string; text: string; icon: string; tint: string };

export const FEATURES: Feature[] = [
  { status: 'Welcome', title: 'Jaeger AI', text: 'The turnkey app for a robot with a character: one agent, its avatar, its voice and its tools.', icon: 'sparkles', tint: '#2f4de0' },
  { status: 'Available', title: 'An avatar with a face', text: 'Choose a supported look from the avatar library. The agent speaks and emotes through it, in the app or on a display.', icon: 'face', tint: '#f3b49a' },
  { status: 'Available', title: 'Runs on your machine', text: 'Local models are the default. Cloud providers are optional and their keys stay in Credentials.', icon: 'cpu', tint: '#a9cdb7' },
  { status: 'Available', title: 'Tools, skills and helpers', text: 'The agent uses tools, follows skills and hands work to helpers. Set how much it may do from the composer.', icon: 'wrench', tint: '#b3b0e6' },
  { status: 'Available', title: 'Talk to it', text: 'Dictate a message with the microphone, or turn on voice mode and take turns speaking.', icon: 'mic', tint: '#e6d39a' },
  { status: 'Available', title: 'Work side by side', text: 'Open the avatar, the workspace and the activity beside the chat, and keep several chats in tabs.', icon: 'window', tint: '#9fc6e8' },
  { status: 'Coming soon', title: 'Full duplex voice', text: 'Speak and be interrupted naturally, without taking turns.', icon: 'waveform', tint: '#e3a9c4' },
  { status: 'Available', title: 'Ask before acting', text: 'Review external actions and integration calls, then approve once or deny. Hardware and host restrictions still apply.', icon: 'shield', tint: '#c9c9c9' },
];
