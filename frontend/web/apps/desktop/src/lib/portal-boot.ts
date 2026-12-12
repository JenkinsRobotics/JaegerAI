import { installArtworkAttributes } from '../app/redesign/artwork'
import { installPortalBrowserChrome } from '../app/redesign/browser-chrome'
import { installLayoutScale } from '../app/redesign/layout-scale'
import { installShellSheetAttribute } from '../app/shell/shell-sheet'
import { installPortalAccentAttribute } from '../store/portal-accent'
import { installPortalDensityAttribute } from '../store/portal-density'
import { installPortalReadingWidthAttribute } from '../store/portal-reading-width'

/** Everything the redesign mirrors onto the document before its first paint: accent, density,
 *  reading width, artwork, UI scale, sheets and browser chrome. */
const PORTAL_BOOT_INSTALLERS = [
  // The redesign's accent ("Make it yours"), on <html> before the first paint like the shell.
  installPortalAccentAttribute,
  installPortalDensityAttribute,
  installPortalReadingWidthAttribute,
  // The launch's artwork (redesign only), on <html> before the first paint so no other art flashes.
  installArtworkAttributes,
  // The web app's own UI scale: the redesign lays out for the room it leaves, as under browser zoom.
  installLayoutScale,
  // The redesign's sheets below wide: CSS lifts the rail into a compact sheet and stands the band down.
  installShellSheetAttribute,
  // The redesign's browser chrome: the theme colour and the safe-area viewport follow the shell.
  installPortalBrowserChrome
] as const

/** Install the Jaeger layout's attributes before the initial render. */
export function installPortalBootAttributes(): void {
  for (const installer of PORTAL_BOOT_INSTALLERS) {
    installer()
  }
}
