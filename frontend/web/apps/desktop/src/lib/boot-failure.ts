import { isTransparentWindow } from './transparent-windows'
type BootPalette = Record<'accent' | 'accentForeground' | 'background' | 'foreground', string>

/** The theme's snapshot that themes/boot-palette.ts writes, or null. Kept here rather than
 *  imported, so the renderer entry never needs another chunk before it can show this notice. */
export function readBootPalette(): BootPalette | null {
  try {
    const value: unknown = JSON.parse(localStorage.getItem('hermes-boot-palette') ?? 'null')
    const fields = ['accent', 'accentForeground', 'background', 'foreground'] as const

    const standalone = (field: (typeof fields)[number]) => {
      const color: unknown = (value as Partial<BootPalette>)[field]

      return typeof color === 'string' && color.trim() !== '' && !/var\(/i.test(color)
    }

    return typeof value === 'object' && value !== null && fields.every(standalone) ? (value as BootPalette) : null
  } catch {
    return null
  }
}

/** Inline Jaeger emblem rendered when app styles or bundles failed to load. */
function brandEmblem(): HTMLElement {
  const badge = document.createElement('div')
  badge.setAttribute('aria-hidden', 'true')
  Object.assign(badge.style, {
    alignItems: 'center',
    background: '#0053fd',
    borderRadius: '10px',
    color: '#ffffff',
    display: 'inline-flex',
    flexShrink: '0',
    height: '56px',
    justifyContent: 'center',
    margin: '0 0 24px',
    width: '40px'
  })

  badge.innerHTML =
    '<svg viewBox="0 0 20 28" width="28" height="40" fill="none" xmlns="http://www.w3.org/2000/svg">' +
    '<path fill="currentColor" d="M6.2 7.2H14.6V10.1H12.2V17.4C12.2 20.5 10.3 22.3 7.5 22.3C6.1 22.3 4.9 21.8 4.1 20.9L5.9 18.8C6.4 19.3 6.9 19.6 7.6 19.6C8.7 19.6 9.3 18.9 9.3 17.3V10.1H6.2V7.2Z"/>' +
    '</svg>'

  return badge
}

// Keep this independent of the app graph: its JavaScript or CSS may have failed to load.
export function showBootFailure(
  error: unknown,
  reload: (url?: string) => void = url => (url ? location.replace(url) : location.reload())
): void {
  console.error('Jaeger failed to load', error)

  const root = document.getElementById('root')

  // A transparent window (the pet, the wake indicator) is click-through or too small for a
  // notice, and would only paint it over the user's desktop: there the cause is logged alone.
  if (!root || root.hasChildNodes() || isTransparentWindow()) {
    return
  }

  // With the theme's snapshot the notice paints its own background as well as its ink, so the
  // pair holds whatever the app's stylesheet did or did not paint behind it. Without one it
  // inherits the page's colours.
  const palette = readBootPalette()
  const notice = document.createElement('main')
  notice.lang = 'en'
  Object.assign(notice.style, {
    ...(palette && {
      background: palette.background,
      color: palette.foreground,
      inset: '0',
      overflow: 'auto',
      position: 'fixed'
    }),
    alignItems: 'center',
    boxSizing: 'border-box',
    colorScheme: 'inherit',
    display: 'flex',
    flexDirection: 'column',
    font: '16px/1.5 system-ui, sans-serif',
    justifyContent: 'center',
    minHeight: '100vh',
    padding: '24px',
    textAlign: 'center'
  })

  // English is intentional: i18n lives in the app graph that failed to load.
  const heading = document.createElement('h1')
  heading.textContent = 'Jaeger couldn’t load'
  heading.style.cssText = 'color: inherit; font-size: 1.125rem; font-weight: 600; margin: 0'

  const message = document.createElement('p')
  message.textContent = 'Part of the app didn’t load; reloading usually fixes it.'
  message.style.cssText = 'font-size: 0.875rem; opacity: 0.7; margin: 16px 0; max-width: 36em'

  const buttonChrome = (filled: boolean) => ({
    font: '500 0.875rem/1.25rem system-ui, sans-serif',
    color: filled ? palette?.accentForeground ?? 'inherit' : 'inherit',
    background: filled ? palette?.accent ?? 'transparent' : 'transparent',
    border: filled && palette ? 'none' : '1px solid currentColor',
    borderRadius: '2.5px',
    padding: '8px 20px',
    cursor: 'pointer'
  })

  const button = document.createElement('button')
  button.type = 'button'
  button.textContent = 'Reload'
  Object.assign(button.style, buttonChrome(true))
  button.addEventListener('click', () => reload())

  const actions = document.createElement('div')
  Object.assign(actions.style, {
    display: 'flex',
    flexWrap: 'wrap',
    gap: '12px',
    justifyContent: 'center'
  })
  actions.append(button)

  const alert = document.createElement('div')
  alert.setAttribute('role', 'alert')
  alert.append(heading, message)
  notice.append(brandEmblem(), alert, actions)
  root.append(notice)
}
