import { describe, expect, it } from 'vitest'

import relayBudget from '@/test/contracts/relay-budget.txt?raw'

import {
  RELAY_DELIVER_BACKEND_CEILING_MS,
  RELAY_DELIVER_SETTLEMENT_MARGIN_MS,
  RELAY_DELIVER_TIMEOUT_MS,
  RELAY_TURN_ATTEMPT_MS,
  RELAY_TURN_LOCK_WAIT_MS,
  RELAY_TURN_MAX_ATTEMPTS
} from './relay-budget'

// Compare the deadline with the independently pinned backend literals.
function pyConstant(name: string): number {
  const match = relayBudget.match(new RegExp(`^${name}\\s*=\\s*(\\d+)`, 'm'))
  expect(match, `${name} must exist as a literal in bots/relay.py`).toBeTruthy()

  return Number(match![1])
}

describe('bot_relay.deliver budget mirrors', () => {
  it('mirrors the backend turn-lock default', () => {
    const lockWaitMatch = relayBudget.match(/"turn_wait_seconds":\s*(\d+)/)

    expect(lockWaitMatch, 'bot_mode.turn_wait_seconds default must exist in config_defaults.py').toBeTruthy()
    expect(RELAY_TURN_LOCK_WAIT_MS).toBe(Number(lockWaitMatch![1]) * 1000)
  })

  it('mirrors the backend per-attempt turn timeout', () => {
    // The backend names both numbers explicitly (bots/relay.py) so the mirror is a
    // constant-to-constant check, not a count of textual subprocess.run(...) call sites.
    expect(RELAY_TURN_ATTEMPT_MS).toBe(pyConstant('TURN_ATTEMPT_TIMEOUT_SECONDS') * 1000)
    expect(RELAY_TURN_MAX_ATTEMPTS).toBe(pyConstant('TURN_MAX_ATTEMPTS'))
  })

  it('shares its settlement margin with the sender-side waiter budget', () => {
    // tests/tools/test_bot_relay.py checks that REPLY_WAIT_SECONDS exceeds the rebuilt sum.
    expect(RELAY_DELIVER_SETTLEMENT_MARGIN_MS).toBe(pyConstant('DESKTOP_DELIVER_SETTLEMENT_MARGIN_SECONDS') * 1000)
  })

  it('keeps the client deadline strictly greater than the backend ceiling', () => {
    // Strictly greater, not equal: a backend that answers at its own limit
    // still has to serialize and transport that answer.
    expect(RELAY_DELIVER_SETTLEMENT_MARGIN_MS, 'settlement margin must be positive').toBeGreaterThan(0)

    // The ceiling is the backend's own worst case: lock wait + every attempt;
    // the mirror tests above tie each term to its Python default.
    expect(RELAY_DELIVER_BACKEND_CEILING_MS).toBe(
      RELAY_TURN_LOCK_WAIT_MS + RELAY_TURN_ATTEMPT_MS * RELAY_TURN_MAX_ATTEMPTS
    )
    expect(RELAY_DELIVER_TIMEOUT_MS).toBe(RELAY_DELIVER_BACKEND_CEILING_MS + RELAY_DELIVER_SETTLEMENT_MARGIN_MS)
  })
})
