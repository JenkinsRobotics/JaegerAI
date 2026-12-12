// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { en } from '@/i18n/en'
import { $interfaceMode, setInterfaceMode } from '@/store/interface-mode'

import { InterfaceModeSettings } from './interface-mode-settings'
import { SETTING_IDS, settingElementId, settingSearchTargets } from './settings-manifest'

const originalMode = $interfaceMode.get()

afterEach(() => {
  cleanup()
  setInterfaceMode(originalMode)
})

describe('InterfaceModeSettings', () => {
  it('mounts without a feedback provider and offers both interface modes in one row', () => {
    render(<InterfaceModeSettings />)
    expect(screen.getByText(en.interfaceMode.title)).toBeTruthy()
    expect(screen.getByText(en.interfaceMode.hint)).toBeTruthy()
    expect(screen.getAllByRole('button').map(button => button.textContent)).toEqual([
      en.interfaceMode.simple.label, en.interfaceMode.advanced.label
    ])
    expect(screen.queryByText(en.simplifiedAgents.title)).toBeNull()
  })

  it('exposes a single command palette destination for the visible control', () => {
    render(<InterfaceModeSettings />)
    const targets = settingSearchTargets(en)
    const options = targets.filter(target => target.label === en.interfaceMode.title)

    expect(options).toHaveLength(1)
    expect(options[0].id).toBe(SETTING_IDS.appearance.interfaceMode)
    expect(options[0].keywords).toEqual(expect.arrayContaining(['simple', 'advanced']))
    const row = document.getElementById(settingElementId(options[0].id))
    expect(row?.contains(screen.getByRole('button', { name: en.interfaceMode.simple.label }))).toBe(true)
    expect(targets.some(target => target.label === en.simplifiedAgents.title)).toBe(false)
  })

  it('switches the live layout in both directions and reflects the selected mode', () => {
    setInterfaceMode('advanced')
    render(<InterfaceModeSettings />)
    const simple = screen.getByRole('button', { name: en.interfaceMode.simple.label, pressed: false })
    const advanced = screen.getByRole('button', { name: en.interfaceMode.advanced.label, pressed: true })

    fireEvent.click(simple)
    expect($interfaceMode.get()).toBe('simple')
    expect(simple.getAttribute('aria-pressed')).toBe('true')
    expect(advanced.getAttribute('aria-pressed')).toBe('false')
    fireEvent.click(advanced)
    expect($interfaceMode.get()).toBe('advanced')
    expect(simple.getAttribute('aria-pressed')).toBe('false')
    expect(advanced.getAttribute('aria-pressed')).toBe('true')
  })
})
