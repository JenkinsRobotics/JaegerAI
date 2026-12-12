// @vitest-environment jsdom
import { atom } from 'nanostores'
import { afterEach, describe, expect, it } from 'vitest'

import { BUNDLED_LOCALES, TRANSLATIONS } from '@/i18n'
import { resetAppLocaleRegistry } from '@/i18n/registry'
import { setRuntimeI18nLocale } from '@/i18n/runtime'
import { providePortalPresentation } from '@/store/shell-presentation'

import { bootReadyCopy, bootStepCopy } from './boot-copy'

interface HostGlobals {
  __JAEGER_AUTH_REQUIRED__?: boolean
  __JAEGER_UI_SURFACE__?: string
  jaegerDesktop?: unknown
}

const win = window as unknown as HostGlobals

function reset() {
  document.documentElement.removeAttribute('data-jaeger-desktop-host')
  delete win.__JAEGER_AUTH_REQUIRED__
  delete win.__JAEGER_UI_SURFACE__
  delete win.jaegerDesktop
  providePortalPresentation(atom(false))
  resetAppLocaleRegistry()
  setRuntimeI18nLocale('en')
}

afterEach(reset)

describe('boot copy by host', () => {
  it('drops the Desktop wording in a browser tab (the Webapp)', () => {
    document.documentElement.dataset.jaegerDesktopHost = 'browser'

    expect(bootStepCopy('startingHermesDesktop')).toBe('Starting Jaeger…')
    expect(bootStepCopy('startingDesktopConnection')).toBe('Starting connection')
    expect(bootReadyCopy()).toBe('Jaeger is ready')
  })

  it('drops it before the bridge writes the marker, from the serving globals', () => {
    win.__JAEGER_UI_SURFACE__ = 'webapp'

    expect(bootStepCopy('startingHermesDesktop')).toBe('Starting Jaeger…')
    expect(bootReadyCopy()).toBe('Jaeger is ready')
  })

  it('uses the native connection wording in native Electron', () => {
    expect(bootStepCopy('startingHermesDesktop')).toBe('Starting Jaeger…')
    expect(bootStepCopy('startingDesktopConnection')).toBe('Starting desktop connection')
    expect(bootReadyCopy()).toBe('Jaeger is ready')
  })

  it('prefers the native host under the Electron preload despite a stale Webapp global', () => {
    win.jaegerDesktop = {}
    win.__JAEGER_UI_SURFACE__ = 'webapp'

    expect(bootStepCopy('startingHermesDesktop')).toBe('Starting Jaeger…')
    expect(bootReadyCopy()).toBe('Jaeger is ready')
  })

  it('follows the host marker written after module import', () => {
    expect(bootStepCopy('startingHermesDesktop')).toBe('Starting Jaeger…')
    document.documentElement.dataset.jaegerDesktopHost = 'browser'
    expect(bootStepCopy('startingHermesDesktop')).toBe('Starting Jaeger…')
  })
})

describe('boot.webapp locale coverage', () => {
  // Every bundled catalog carries a Webapp boot copy that actually drops the Desktop wording, so
  // no locale silently falls back to its classic string on the browser host.
  it.each(BUNDLED_LOCALES)('%s localizes the Webapp boot copy', locale => {
    const boot = TRANSLATIONS[locale].boot

    expect(boot.webapp.ready).toContain('Jaeger')
    expect(boot.webapp.ready).not.toMatch(/Hermes|Desktop/i)
    expect(boot.webapp.steps.startingHermes).toContain('Jaeger')
    expect(boot.webapp.steps.startingHermes).not.toMatch(/Hermes|Desktop/i)
    expect(boot.webapp.steps.startingConnection).not.toBe(boot.steps.startingDesktopConnection)
  })
})
