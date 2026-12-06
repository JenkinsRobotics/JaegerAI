export type DispatchAction = 'send' | 'queue' | 'steer' | 'resume' | 'status' | 'stop';
export type DispatchState = { working: boolean; waiting: boolean };

export function composerAction(state: DispatchState, hasDraft: boolean): DispatchAction | 'voice' {
  if (!hasDraft) return 'voice';
  if (state.waiting) return 'resume';
  return state.working ? 'queue' : 'send';
}

export function spokenAction(utterance: string, state: DispatchState): Exclude<DispatchAction, 'stop'> | 'clarify' {
  const text = utterance.trim().toLowerCase();
  if (/^(?:what(?:'s| is) (?:the )?status|what are you (?:doing|working on)|how(?:'s| is) (?:it going|the (?:work|task))|(?:give me (?:a )?)?status(?: update)?\b|any progress)/.test(text)) return 'status';
  if (/^(?:stop (?:work|the (?:work|task|run))|cancel (?:work|the (?:work|task|run)))\b/.test(text)) return 'clarify';
  if (state.waiting) {
    if (/^(?:queue|after (?:this|that)|while you(?:'re| are) at it|actually|instead)\b/.test(text)) return 'clarify';
    return 'resume';
  }
  if (!state.working) {
    if (/^(?:queue|steer|actually|instead|after (?:this|that))\b/.test(text)) return 'clarify';
    return 'send';
  }
  if (/^(?:queue|after (?:this|that)|when you(?:'re| are) done|while you(?:'re| are) at it)\b/.test(text) || /\b(?:next|after this)\.?$/.test(text)) return 'queue';
  if (/^(?:actually|instead|steer)\b/.test(text) || /\binstead\.?$/.test(text)) return 'steer';
  return 'clarify';
}
