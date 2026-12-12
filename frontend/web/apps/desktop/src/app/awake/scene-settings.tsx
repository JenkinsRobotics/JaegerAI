const labels = { menu: 'Menu bar scene', desktop: 'Floating desktop scene', workspace: 'Workspace background' }
const surfaces = ['menu', 'desktop', 'workspace'] as const
const controls = ['size', 'opacity'] as const
type Surface = typeof surfaces[number]
type Control = typeof controls[number]
type Percent = `${Surface}_${Control}`
export type DisplayChoices = Record<Control, number[]>
export type SceneSettings = Record<Surface, boolean> & Partial<Record<Percent, number>>

export function SceneControls({ choices, settings, save }: {
  choices?: DisplayChoices
  settings: SceneSettings
  save: (patch: Partial<SceneSettings>) => void
}) {
  return (
    <div className="ja-display-controls">
      {surfaces.map(surface => (
        <div className="ja-display-row" key={surface}>
          <label className="ja-awake-row">{labels[surface]}
            <input checked={settings[surface]} onChange={e => save({ [surface]: e.target.checked })} type="checkbox" />
          </label>
          {choices && <div className="ja-display-values">{controls.map(control => {
            const key: Percent = `${surface}_${control}`

            return (
              <label key={key}>
                {control === 'size' ? 'Size' : 'Opacity'}
                <select aria-label={labels[surface] + ' ' + control} onChange={e => save({ [key]: Number(e.target.value) })} value={settings[key]}>
                  {choices[control].map(value => <option key={value} value={value}>{value}%</option>)}
                </select>
              </label>
            )
          })}</div>}
        </div>
      ))}
    </div>
  )
}
