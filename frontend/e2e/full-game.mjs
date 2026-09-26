import { chromium } from 'playwright'
import { request } from 'playwright'

const WEB = 'http://127.0.0.1:5173'
const API = 'http://127.0.0.1:8000'

let passed = 0
let failed = 0
function ok(condition, label) {
  if (condition) {
    passed += 1
    console.log(`  PASS ${label}`)
  } else {
    failed += 1
    console.error(`  FAIL ${label}`)
  }
  return condition
}

async function waitFor(fn, label, timeout = 20000, interval = 500) {
  const deadline = Date.now() + timeout
  let last
  while (Date.now() < deadline) {
    try {
      last = await fn()
      if (last) return last
    } catch { /* retry */ }
    await new Promise((resolve) => setTimeout(resolve, interval))
  }
  throw new Error(`Timed out waiting for: ${label} (last=${JSON.stringify(last)})`)
}

async function main() {
  // Sanity check the running stack.
  const health = await fetch(`${API}/health`).then((r) => r.json())
  if (health.status !== 'healthy') throw new Error('Backend health check failed')
  const rootResp = await fetch(`${WEB}/`)
  if (!rootResp.ok) throw new Error(`Frontend not reachable (${rootResp.status})`)

  const browser = await chromium.launch({ channel: 'chrome' })
  const apiCtx = await request.newContext({ baseURL: API })
  const godCtx = await browser.newContext()
  const godPage = await godCtx.newPage()
  const protCtx = await browser.newContext()
  const protPage = await protCtx.newPage()

  let gameId = null
  let roomCode = null
  const playerIds = {}

  try {
    // ---- God creates the game via the UI ----
    await godPage.goto(WEB)
    await godPage.getByRole('button', { name: 'Create Game', exact: true }).first().click()
    await godPage.locator('.mode-card').filter({ hasText: 'normal' }).click()
    await waitFor(async () => (await godPage.locator('.panel-screen .primary-button:has-text("Create Game")').isEnabled()) === true, 'create button enabled')
    await godPage.locator('.panel-screen .primary-button:has-text("Create Game")').click()
    await waitFor(async () => (await godPage.locator('.lobby-heading h2').count()) > 0, 'god lobby header')
    roomCode = (await godPage.locator('.lobby-heading h2').textContent()).trim()
    ok(/^[A-Z0-9]{6}$/.test(roomCode), `God created game ${roomCode}`)

    { const r = await apiCtx.get(`/games/${roomCode}`); gameId = r.ok() ? (await r.json()).id : null }

    // ---- Protagonist joins via the UI ----
    await protPage.goto(WEB)
    await protPage.getByRole('button', { name: 'Join Game', exact: true }).click()
    await protPage.getByPlaceholder('ABC123').fill(roomCode)
    await protPage.getByPlaceholder('Your name').fill('Alice')
    await protPage.locator('.panel-screen button:has-text("Join Game")').click()
    await waitFor(async () => (await protPage.locator('.lobby-heading h2').textContent()).trim() === roomCode, 'protagonist in player lobby')
    ok(true, 'Protagonist joined via the UI')

    // ---- Seven more players join through the API (bots) ----
    const botNames = ['Bob1', 'Bob2', 'Bob3', 'Bob4', 'Bob5', 'Bob6', 'Bob7']
    const botTokens = []
    for (const name of botNames) {
      const r = await apiCtx.post(`/games/${roomCode}/join`, { data: { display_name: name } })
      if (r.status() !== 201) throw new Error(`Join ${name} failed: ${r.status()} ${await r.text()}`)
      const body = await r.json()
      playerIds[name] = body.player_id
      botTokens.push(body.reconnect_token)
    }

    // God page should now show 8/40 players.
    await waitFor(async () => (await godPage.locator('.roster-card .card-heading strong').textContent()).includes('8 /'), '8 players visible to God')

    // ---- God starts role assignment via UI ----
    await godPage.getByRole('button', { name: 'Start Role Assignment', exact: true }).click()
    await waitFor(async () => (await godPage.locator('.assignment-panel').count()) > 0, 'role assignment panel')
    ok(true, 'God started role assignment')

    // ---- God assigns roles via UI (seat order) ----
    const seatRoles = ['cop', 'king', 'doctor', 'normal_villager', 'normal_villager', 'normal_villager', 'godfather', 'assassin']
    const rows = godPage.locator('.assignment-row')
    if (await rows.count() !== 8) throw new Error(`Expected 8 assignment rows, got ${await rows.count()}`)
    for (let i = 0; i < seatRoles.length; i += 1) {
      await rows.nth(i).locator('select').selectOption(seatRoles[i])
    }
    await godPage.getByRole('button', { name: 'Assign Roles & Start Round 0', exact: true }).click()
    await waitFor(async () => {
      const count = await godPage.locator('.phase-badge').textContent()
      return count?.startsWith('DAY')
    }, 'round 0 day begins')
    ok(true, 'God assigned roles and Round 0 Day began')

    // Protagonist should see their role.
    await waitFor(async () => {
      const line = protPage.locator('.phase-card .stat-line').filter({ hasText: 'Your role' })
      const strong = await line.getByRole('strong').textContent().catch(() => '')
      return strong?.trim() === 'cop'
    }, 'protagonist sees cop role')
    ok(true, 'Protagonist sees their cop role in the UI')

    // ---- Round 0 Day: powers must NOT be selectable ----
    const dayPowerOptions = await protPage.locator('.night-action-panel option').filter({ hasText: 'Check Alignment' }).count()
    ok(dayPowerOptions === 0, 'Round 0 Day blocks the COP check power in the UI')

    // ---- Round 0 Day vote ----
    await godPage.getByRole('button', { name: 'Start Top Group Voting', exact: true }).click()
    await waitFor(async () => {
      const badge = await protPage.locator('.day-vote-panel .action-heading strong').textContent().catch(() => '')
      return badge?.trim() === 'TOP GROUP'
    }, 'top group voting active for protagonist')

    // All living players (8) vote to eliminate the Mafia Outsider (Bob7).
    for (const token of botTokens) {
      const r = await apiCtx.post(`/games/${roomCode}/vote`, { data: { reconnect_token: token, stage: 'TOP_GROUP', target_id: playerIds['Bob7'] } })
      if (!r.ok()) throw new Error(`Bot top-group vote failed: ${r.status()} ${await r.text()}`)
    }
    await protPage.locator('.day-vote-panel select').selectOption(playerIds['Bob7'])
    await protPage.getByRole('button', { name: 'Submit Vote', exact: true }).click()
    await waitFor(async () => (await protPage.locator('.day-vote-panel .action-success').count()) > 0, 'protagonist cast top-group vote')

    await godPage.getByRole('button', { name: 'Resolve Top Group', exact: true }).click()
    await waitFor(async () => {
      const badge = await godPage.locator('.day-vote-panel .action-heading strong').textContent().catch(() => '')
      return badge?.trim() === 'TOP GROUP'
    }, 'top group resolved showing candidates')

    await godPage.getByRole('button', { name: 'Start Final Voting', exact: true }).click()
    await waitFor(async () => {
      const badge = await protPage.locator('.day-vote-panel .action-heading strong').textContent().catch(() => '')
      return badge?.trim() === 'FINAL'
    }, 'final voting active')

    for (const token of botTokens) {
      const r = await apiCtx.post(`/games/${roomCode}/vote`, { data: { reconnect_token: token, stage: 'FINAL', target_id: playerIds['Bob7'] } })
      if (!r.ok()) throw new Error(`Bot final vote failed: ${r.status()} ${await r.text()}`)
    }
    await protPage.locator('.day-vote-panel select').selectOption(playerIds['Bob7'])
    await protPage.getByRole('button', { name: 'Submit Vote', exact: true }).click()
    await waitFor(async () => (await protPage.locator('.day-vote-panel .action-success').count()) > 0, 'protagonist cast final vote')

    await godPage.getByRole('button', { name: 'Resolve Final Vote', exact: true }).click()
    await waitFor(async () => {
      const badge = await godPage.locator('.phase-badge').textContent()
      return badge?.startsWith('NIGHT')
    }, 'final resolved and Night 0 begins')
    ok(true, 'Round 0 day eliminated a player (Bob7) and started Night 0')
    await waitFor(async () => {
      const badge = await protPage.locator('.phase-badge').textContent()
      return badge?.startsWith('NIGHT')
    }, 'protagonist sees Night 0')

    // ---- Night 0: protagonist uses the COP power via the UI ----
    await waitFor(async () => (await protPage.locator('.night-action-panel option').filter({ hasText: 'Check Alignment' }).count()) === 1, 'COP check power selectable at night')
    await protPage.locator('.night-action-panel select').first().selectOption('check_alignment')
    await protPage.locator('.night-action-panel label').filter({ hasText: 'Target' }).locator('select').selectOption(playerIds['Bob6'])
    await protPage.getByRole('button', { name: 'Submit Action', exact: true }).click()
    await waitFor(async () => {
      const text = await protPage.locator('.night-action-panel .action-success').textContent().catch(() => '')
      return text?.includes('Check Alignment')
    }, 'COP check submitted')
    ok(true, 'Protagonist submitted the COP check at night via the UI')

    // ---- The Godfather (sole living Group Mafia) submits the primary kill vote ----
    {
      const index = botNames.indexOf('Bob6')
      const r = await apiCtx.post(`/games/${roomCode}/mafia-vote`, {
        data: { reconnect_token: botTokens[index], stage: 'PRIMARY', target_id: playerIds['Bob3'] },
      })
      if (!r.ok()) throw new Error(`Mafia vote failed: ${r.status()} ${await r.text()}`)
    }
    ok(true, 'Godfather submitted the collective kill vote')

    // ---- God resolves the night via the UI ----
    await godPage.getByRole('button', { name: 'Resolve Night', exact: true }).click()
    await waitFor(async () => {
      const label = await godPage.getByRole('button', { name: /Start Morning/ }).isEnabled().catch(() => false)
      return label
    }, 'Start Morning enabled after resolution')
    ok(true, 'God resolved Night 0 via the UI')

    // Bob3 must now be dead (API), and night_resolved surfaced.
    const godToken = await godPage.evaluate(() => {
      const key = Object.keys(localStorage).find((k) => k.startsWith('mafiamadness:god:'))
      return key ? localStorage.getItem(key) : null
    })
    const godStateResp = await apiCtx.get(`/games/${roomCode}/god/state?god_token=${godToken}`)
    if (!godStateResp.ok()) throw new Error(`God state failed: ${godStateResp.status()} ${await godStateResp.text()}`)
    const godState = await godStateResp.json()
    const bob3 = godState.players.find((p) => p.display_name === 'Bob3')
    ok(bob3 && bob3.alive === false, 'Bob3 eliminated by the Mafia group kill')
    ok(godState.night_resolved === true, 'God state reports night_resolved=true after resolve-night')

    // ---- Protagonist sees the night_resolved gating placeholder ----
    await waitFor(async () => {
      const text = await protPage.locator('.night-action-panel').textContent().catch(() => '')
      return text?.includes('already resolved this night')
    }, 'protagonist gated out of night powers after resolution')
    ok(true, 'Night-resolved gating placeholder shown to the protagonist')

    // ---- Refresh restores the live session ----
    await protPage.reload()
    await waitFor(async () => {
      const header = await protPage.locator('.lobby-heading .eyebrow').textContent().catch(() => '')
      return header?.includes('LIVE GAME')
    }, 'session restored after refresh')
    ok(true, 'Refresh restores the live player session (screen, not home)')
    await waitFor(async () => {
      const strong = await protPage.locator('.phase-card .stat-line').filter({ hasText: 'Your role' }).getByRole('strong').textContent().catch(() => '')
      return strong?.trim() === 'cop'
    }, 'role still cop after refresh')
    ok(true, 'Protagonist still sees their cop role after refresh')
    await waitFor(async () => {
      const text = await protPage.locator('.night-action-panel').textContent().catch(() => '')
      return text?.includes('already resolved this night')
    }, 'night_resolved gating still applied after refresh')
    ok(true, 'night_resolved gating survives a page refresh')

    // ---- Morning / Victory Check / Day 1 ----
    await godPage.getByRole('button', { name: 'Start Morning', exact: true }).click()
    await waitFor(async () => {
      const badge = await protPage.locator('.phase-badge').textContent().catch(() => '')
      return badge?.startsWith('MORNING')
    }, 'protagonist sees Morning')
    ok(true, 'Morning announced to players')

    await godPage.getByRole('button', { name: 'Start Victory Check', exact: true }).click()
    await waitFor(async () => {
      const badge = await godPage.locator('.phase-badge').textContent().catch(() => '')
      return badge?.startsWith('VICTORY CHECK')
    }, 'victory check reached')
    await godPage.getByRole('button', { name: 'Resolve Victory Check', exact: true }).click()
    await waitFor(async () => {
      const badge = await godPage.locator('.phase-badge').textContent().catch(() => '')
      return badge === 'DAY'
    }, 'Day 1 begins after victory check')
    ok(true, 'Night 0 -> Morning -> Victory Check -> Day 1 loop advanced')

    // ---- Round 1 Day vote (Bob7 died at Day 0, Bob3 at Night 0; Bob4 still alive) ----
    const livingBotNames = botNames.filter((name) => name !== 'Bob7' && name !== 'Bob3')
    const livingBotTokens = botNames.map((name, index) => (livingBotNames.includes(name) ? botTokens[index] : null)).filter(Boolean)
    await godPage.getByRole('button', { name: 'Start Top Group Voting', exact: true }).click()
    await waitFor(async () => {
      const count = await protPage.locator('.day-vote-panel select option').count()
      return count > 1
    }, 'round 1 top group voting open for protagonist')

    for (const token of livingBotTokens) {
      const r = await apiCtx.post(`/games/${roomCode}/vote`, { data: { reconnect_token: token, stage: 'TOP_GROUP', target_id: playerIds['Bob2'] } })
      if (!r.ok()) throw new Error(`R1 top-group bot vote failed: ${r.status()} ${await r.text()}`)
    }
    await protPage.locator('.day-vote-panel select').selectOption(playerIds['Bob2'])
    await protPage.getByRole('button', { name: 'Submit Vote', exact: true }).click()
    await waitFor(async () => (await protPage.locator('.day-vote-panel .action-success').count()) > 0, 'protagonist voted round 1 top group')

    await godPage.getByRole('button', { name: 'Resolve Top Group', exact: true }).click()
    await waitFor(async () => {
      const badge = await godPage.locator('.day-vote-panel .action-heading strong').textContent().catch(() => '')
      return badge?.trim() === 'TOP GROUP'
    }, 'round 1 top group resolved')
    await godPage.getByRole('button', { name: 'Start Final Voting', exact: true }).click()
    await waitFor(async () => {
      const badge = await protPage.locator('.day-vote-panel .action-heading strong').textContent().catch(() => '')
      return badge?.trim() === 'FINAL'
    }, 'round 1 final voting active')
    for (const token of livingBotTokens) {
      const r = await apiCtx.post(`/games/${roomCode}/vote`, { data: { reconnect_token: token, stage: 'FINAL', target_id: playerIds['Bob2'] } })
      if (!r.ok()) throw new Error(`R1 final bot vote failed: ${r.status()} ${await r.text()}`)
    }
    await protPage.locator('.day-vote-panel select').selectOption(playerIds['Bob2'])
    await protPage.getByRole('button', { name: 'Submit Vote', exact: true }).click()
    await waitFor(async () => (await protPage.locator('.day-vote-panel .action-success').count()) > 0, 'protagonist voted round 1 final')
    await godPage.getByRole('button', { name: 'Resolve Final Vote', exact: true }).click()
    await waitFor(async () => {
      const badge = await godPage.locator('.phase-badge').textContent().catch(() => '')
      return badge?.startsWith('NIGHT')
    }, 'round 1 final resolved -> Night 1')
    ok(true, 'Round 1 day vote eliminated Bob2 and started Night 1')

    // ---- Night 1: second COP check + mafia kill ----
    await waitFor(async () => (await protPage.locator('.night-action-panel option').filter({ hasText: 'Check Alignment' }).count()) === 1, 'COP power available again in Night 1')
    await protPage.locator('.night-action-panel select').first().selectOption('check_alignment')
    await protPage.locator('.night-action-panel label').filter({ hasText: 'Target' }).locator('select').selectOption(playerIds['Bob6'])
    await protPage.getByRole('button', { name: 'Submit Action', exact: true }).click()
    await waitFor(async () => {
      const text = await protPage.locator('.night-action-panel .action-success').textContent().catch(() => '')
      return text?.includes('Check Alignment')
    }, 'second COP check submitted')
    ok(true, 'Protagonist used the COP power again in Night 1 (repeatable)')

    {
      const index = botNames.indexOf('Bob6')
      const r = await apiCtx.post(`/games/${roomCode}/mafia-vote`, {
        data: { reconnect_token: botTokens[index], stage: 'PRIMARY', target_id: playerIds['Bob5'] },
      })
      if (!r.ok()) throw new Error(`Night-1 mafia vote failed: ${r.status()} ${await r.text()}`)
    }
    await godPage.getByRole('button', { name: 'Resolve Night', exact: true }).click()
    await waitFor(async () => {
      const enabled = await godPage.getByRole('button', { name: /Start Morning/ }).isEnabled().catch(() => false)
      return enabled
    }, 'Night 1 resolved')
    await waitFor(async () => {
      const text = await protPage.locator('.night-action-panel').textContent().catch(() => '')
      return text?.includes('already resolved this night')
    }, 'night_resolved gating shown again in Night 1')
    ok(true, 'Night 1 resolved and gating placeholder re-applied')

    // ---- Morning 1 -> Victory Check -> natural MAFIA_WIN (villagers 3 <= 3x mafia) ----
    await godPage.getByRole('button', { name: 'Start Morning', exact: true }).click()
    await waitFor(async () => {
      const badge = await protPage.locator('.phase-badge').textContent().catch(() => '')
      return badge?.startsWith('MORNING')
    }, 'Morning 1 announced')
    await godPage.getByRole('button', { name: 'Start Victory Check', exact: true }).click()
    await waitFor(async () => {
      const badge = await godPage.locator('.phase-badge').textContent().catch(() => '')
      return badge?.startsWith('VICTORY CHECK')
    }, 'victory check reached (round 1)')
    await godPage.getByRole('button', { name: 'Resolve Victory Check', exact: true }).click()
    await waitFor(async () => {
      const count = await godPage.getByText('The game has ended. All final state is preserved by the backend.').count()
      return count > 0
    }, 'God sees game over after the round 1 victory check')
    ok(true, 'Mafia won via the locked ratio victory rule; God dashboard shows game over')

    const finalState = await apiCtx.get(`/games/${roomCode}/god/state?god_token=${godToken}`).then(async (r) => (r.ok() ? (await r.json()) : null))
    ok(finalState?.status === 'GAME_OVER', 'Backend persisted GAME_OVER status')
  } finally {
    await browser.close()
    await apiCtx.dispose()
  }

  console.log(`\nE2E RESULT: ${passed} passed, ${failed} failed`)
  if (failed > 0) process.exitCode = 1
}

main().catch((err) => {
  console.error('E2E ERROR:', err)
  process.exitCode = 1
})