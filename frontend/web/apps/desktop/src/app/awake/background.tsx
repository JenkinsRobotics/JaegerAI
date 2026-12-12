const profiles: Record<string, string> = {
  power_saving: 'Power Saving · on events',
  balanced: 'Balanced · every 15 minutes',
  continuous: 'Always Thinking · every minute'
}
const activities: Record<string, string> = {
  reflect: 'Suggest reviewing a goal',
  goals: 'Advance authorized goals',
  explore: 'Look for patterns locally',
  adaptive: 'Choose review or goal work',
  configured: 'Use all configured initiatives'
}

export type BackgroundSettings = {
  intelligence?: string
  idle_activity?: string
  checks_per_hour?: number
  max_review_minutes?: number
  background_paused?: boolean
}

export function backgroundSummary(s: BackgroundSettings) {
  if (!s.intelligence || !s.idle_activity) return ''
  return ' · ' + [profiles[s.intelligence], activities[s.idle_activity],
    s.background_paused ? 'paused' : s.checks_per_hour + ' checks/h'].join(' · ')
}

export type ReviewTiming = {
  effective_s: number
  baseline_s: number
  saved_checks: number
  reason: 'quiet' | 'activity' | 'collecting' | 'inconclusive' | 'expired'
  evaluated_at: number
}

const reasons: Record<ReviewTiming['reason'], string> = {
  quiet: 'Two quiet checks suggested a longer interval. On two later checks it would have saved one empty review.',
  activity: 'A goal became available. The original interval is back.',
  collecting: 'Waiting for four independent checks.',
  inconclusive: 'No clear saving. Keeping the original interval.',
  expired: 'Trial expired. Using the original interval.'
}

export function BackgroundControls({ settings, save, timing }: {
  timing?: ReviewTiming | null
  settings: BackgroundSettings
  save: (patch: BackgroundSettings) => void
}) {
  return (
    <>
      <h3>While you’re away</h3>
      <label className="ja-awake-row">Intelligence profile
        <select value={settings.intelligence} onChange={event => save({ intelligence: event.target.value })}>
          {Object.entries(profiles).map(([id, text]) => <option key={id} value={id}>{text}</option>)}
        </select>
      </label>
      <label className="ja-awake-row">Personal activity
        <select value={settings.idle_activity} onChange={event => save({ idle_activity: event.target.value })}>
          {Object.entries(activities).map(([id, text]) => <option key={id} value={id}>{text}</option>)}
        </select>
      </label>
      <label className="ja-awake-row">Checks per hour
        <select value={settings.checks_per_hour} onChange={event => save({ checks_per_hour: Number(event.target.value) })}>
          {[0, 1, 4, 12, 30, 60].map(value => <option key={value} value={value}>{value || 'Off'}</option>)}
        </select>
      </label>
      <label className="ja-awake-row">Pause personal activity
        <input type="checkbox" checked={settings.background_paused}
          onChange={event => save({ background_paused: event.target.checked })} />
      </label>
      {settings.intelligence === 'continuous' && settings.idle_activity === 'reflect' && <>
        <label className="ja-awake-row">Adapt the review interval
          <select value={settings.max_review_minutes ?? 0} onChange={event => save({ max_review_minutes: Number(event.target.value) })}>
            <option value="0">Off · every minute</option>
            <option value="2">Allow 1–2 minutes</option>
          </select>
        </label>
        {timing && <p role="status">
          {timing.baseline_s}s default · {timing.effective_s}s now · {new Date(timing.evaluated_at * 1000).toLocaleTimeString()}
          {' '}{reasons[timing.reason]}
        </p>}
      </>}
      <p>The hourly cap applies across restarts. Checks wait for spare capacity. Pausing stops new checks.
        Jobs already started keep their own controls.</p>
      <p>{settings.idle_activity === 'reflect' ? 'Review suggestions appear only in Activity. No model is called.'
        : settings.idle_activity === 'explore' ? 'Checks the local knowledge graph for patterns without calling a model.'
        : 'Goal work requires separate autonomy permission and can run tools or use your configured model.'}
        {settings.idle_activity === 'configured' && ' Includes plan discovery, memory maintenance and connected game activity.'}</p>
    </>
  )
}
