import { useEffect, useMemo, useState, type ChangeEvent, type SetStateAction } from 'react'
import {
  createGame,
  getGodGameState,
  godRemovePlayer,
  getPlayerGameState,
  joinGame,
  setupRoles,
  updateRoundZeroRoles,
  startRoleAssignment,
  resolveNight,
  startMorning,
  startVictoryCheck,
  resolveVictoryCheck,
  pauseGame, resumeGame, endGame, cancelGame, resolveDayInterruption,
  submitPlayerAction,
  submitSurvivorReplacement,
  startDayVoteTopGroup,
  resolveDayVoteTopGroup,
  startDayVoteFinal,
  completeDayVote,
  startNight,
  submitDayVote,
  assignLateRole,
  submitStatement,
  getGameHistory,
  getMafiaVoteState,
  submitMafiaVote,
  getGrannySacrificeState, submitGrannySacrificeVote, getGodGrannySacrificeState, resolveGrannySacrifice,
} from './api/games'
import { connectGameSocket } from './socket/socket'
import type { ActionKind, GameMode, GodGameState, PublicPlayerState, JsonObject, JsonValue, PlayerGameState, SpectatorGameState, RoleAssignment, VoteStage, PublicGameEvent, PersonalActionHistoryEntry } from './types/game'
import { getRolesForMode } from './config/roles'
import './App.css'

type Screen = 'home' | 'create' | 'join' | 'godLobby' | 'playerLobby'
type LiveState = PlayerGameState | GodGameState | SpectatorGameState

const EMPTY_DAY_INTERRUPTION = { pending: false, resolved: false, requests: [] as { request_id:string; actor_id:string; kind:string; target_id:string; accepted_at:number }[] }

const EMPTY_DAY_VOTE = {
  round_number: null,
  active_stage: null,
  legal_candidate_ids: [],
  top_group_ids: [],
  final_candidate_ids: [],
  tie_break_candidate_ids: [],
  survivor_replacement_used: false,
}

function normalizeLiveState(state: LiveState): LiveState {
  if (isSpectatorState(state)) {
    return {
      ...state,
      morning_announcement: state.morning_announcement ?? null,
      day_interruption: state.day_interruption ?? EMPTY_DAY_INTERRUPTION,
      day_result_pending: state.day_result_pending ?? false,
    }
  }

  if (isPlayerState(state)) {
    return {
      ...state,
      day_vote: state.day_vote ?? EMPTY_DAY_VOTE,
      day_interruption: state.day_interruption ?? EMPTY_DAY_INTERRUPTION,
      day_result_pending: state.day_result_pending ?? false,
    }
  }

  return {
    ...state,
    day_vote: state.day_vote ?? EMPTY_DAY_VOTE,
    day_interruption: state.day_interruption ?? EMPTY_DAY_INTERRUPTION,
    day_result_pending: state.day_result_pending ?? false,
  }
}

function isSpectatorState(state: LiveState | null): state is SpectatorGameState {
  return Boolean(state && 'participant_type' in state && state.participant_type === 'SPECTATOR')
}

function isPlayerState(state: LiveState | null): state is PlayerGameState {
  return Boolean(
    state
    && 'me' in state
    && (state.participant_type === 'PLAYER' || state.participant_type === 'DEMIGOD'),
  )
}

function isInteractiveControlFocused() {
  if (typeof document === 'undefined') return false
  const active = document.activeElement
  return active instanceof HTMLSelectElement
    || active instanceof HTMLInputElement
    || active instanceof HTMLTextAreaElement
  }

function isGodState(state: LiveState | null): state is GodGameState {
  return Boolean(state && 'god_player_id' in state && !('me' in state))
}

/**
 * God state contains the complete non-banned roster in `players`.
 * Derive the secondary roster from that authoritative list as a fallback
 * so a live state payload can never temporarily hide dead/late players
 * merely because its denormalized `inactive_players` field is stale/missing.
 */
function getGodInactivePlayers(state: GodGameState | null): PublicPlayerState[] {
  if (!state) return []

  const byId = new Map<string, PublicPlayerState>()
  for (const player of state.inactive_players ?? []) {
    byId.set(player.player_id, player)
  }

  for (const player of state.players) {
    const isDead = player.participant_type === 'PLAYER' && player.in_game && !player.alive
    const isLateJoiner = player.participant_type === 'SPECTATOR'
    if ((isDead || isLateJoiner) && !byId.has(player.player_id)) {
      byId.set(player.player_id, {
        player_id: player.player_id,
        display_name: player.display_name,
        seat: player.seat,
        alive: player.alive,
        in_game: player.in_game,
      })
    }
  }

  return Array.from(byId.values())
}


function App() {
  const [screen, setScreen] = useState<Screen>('home')
  const [mode, setMode] = useState<GameMode>('normal')
  const [roomCode, setRoomCode] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [activeRoom, setActiveRoom] = useState<string | null>(null)
  const [liveState, setLiveState] = useState<LiveState | null>(null)
  const [socketConnected, setSocketConnected] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [publicEvents, setPublicEvents] = useState<PublicGameEvent[]>([])
  const [eventNotification, setEventNotification] = useState<PublicGameEvent | null>(null)

  // Restore the most recent session after a browser refresh so a God or
  // player is returned to their live screen instead of the home page.
  useEffect(() => {
    const marker = localStorage.getItem('mafiamadness:last_session')
    if (!marker) return
    try {
      const parsed = JSON.parse(marker) as { kind: 'god' | 'player'; room: string }
      const token = localStorage.getItem(`mafiamadness:${parsed.kind}:${parsed.room}`)
      if (!token || !['god', 'player'].includes(parsed.kind) || !parsed.room) {
        localStorage.removeItem('mafiamadness:last_session')
        return
      }
      setActiveRoom(parsed.room)
      setScreen(parsed.kind === 'god' ? 'godLobby' : 'playerLobby')
    } catch {
      localStorage.removeItem('mafiamadness:last_session')
    }
  }, [])

  const activeToken = useMemo(() => {
    if (!activeRoom) return null
    if (screen === 'godLobby') return localStorage.getItem(`mafiamadness:god:${activeRoom}`)
    if (screen === 'playerLobby') return localStorage.getItem(`mafiamadness:player:${activeRoom}`)
    return null
  }, [activeRoom, screen])

  useEffect(() => {
    if (!activeRoom || !activeToken || !['godLobby', 'playerLobby'].includes(screen)) return

    let cancelled = false
    const socket = screen === 'godLobby'
      ? connectGameSocket({ god_token: activeToken })
      : connectGameSocket({ reconnect_token: activeToken })

    const loadInitialState = async () => {
      try {
        const state = screen === 'godLobby'
          ? await getGodGameState(activeRoom, activeToken)
          : await getPlayerGameState(activeRoom, activeToken)
        if (!cancelled && !isInteractiveControlFocused()) setLiveState(normalizeLiveState(state))
      } catch (caught) {
        if (!cancelled) setError(caught instanceof Error ? caught.message : 'Unable to load game state.')
      }
    }

    socket.on('connect', () => {
      if (!cancelled) setSocketConnected(true)
    })
    socket.on('disconnect', () => {
      if (!cancelled) setSocketConnected(false)
    })
    socket.on('connect_error', (reason) => {
      if (!cancelled) setError(`Realtime connection failed: ${reason.message}`)
    })

    const stateEvent = screen === 'godLobby' ? 'god_state' : 'game_state'
    socket.on(stateEvent, (state: LiveState) => {
      if (!cancelled) {
        if (!isInteractiveControlFocused()) setLiveState(normalizeLiveState(state))
        setError(null)
      }
    })

    socket.on('game_event', (event: PublicGameEvent) => {
      if (!cancelled) {
        setPublicEvents((current) => [...current, event])
      }
    })

    void loadInitialState()

    // Socket.IO is the primary realtime channel, but not every backend mutation
    // necessarily emits a state event (for example, the day-vote completion
    // endpoint performs the elimination and starts Night in one transaction).
    // Keep a lightweight REST sync running so every player sees the same
    // authoritative phase, roster and voting candidates even when an event is
    // not emitted or a socket event is missed.
    const recoverConnection = () => {
      if (cancelled) return
      if (document.visibilityState === 'visible' && !socket.connected) {
        socket.connect()
      }
      if (document.visibilityState === 'visible') {
        void loadInitialState()
      }
    }

    const handleVisibilityChange = () => {
      // Never disconnect because a tab becomes hidden. Browsers may throttle
      // background work, so refresh/reconnect immediately when the player
      // returns to the game.
      if (document.visibilityState === 'visible') {
        recoverConnection()
      }
    }

    const handleNetworkOnline = () => recoverConnection()

    document.addEventListener('visibilitychange', handleVisibilityChange)
    window.addEventListener('online', handleNetworkOnline)

    const syncInterval = window.setInterval(() => {
      // Background tabs are commonly throttled by browsers. The socket remains
      // the primary realtime channel; REST polling is only a visible-tab
      // consistency fallback.
      if (document.visibilityState === 'visible') {
        void loadInitialState()
      }
    }, 1500)

    return () => {
      cancelled = true
      window.clearInterval(syncInterval)
      document.removeEventListener('visibilitychange', handleVisibilityChange)
      window.removeEventListener('online', handleNetworkOnline)
      socket.disconnect()
      setSocketConnected(false)
      setPublicEvents([])
    }
  }, [activeRoom, activeToken, screen])

  function goHome() {
    setError(null)
    setLiveState(null)
    setActiveRoom(null)
    localStorage.removeItem('mafiamadness:last_session')
    setScreen('home')
  }

  async function handleCreateGame() {
    setError(null)
    setBusy(true)
    try {
      const result = await createGame(mode)
      localStorage.setItem(`mafiamadness:god:${result.room_code}`, result.god_token)
      localStorage.setItem(
        'mafiamadness:last_session',
        JSON.stringify({ kind: 'god', room: result.room_code }),
      )
      setActiveRoom(result.room_code)
      setLiveState(null)
      setScreen('godLobby')
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to create the game.')
    } finally {
      setBusy(false)
    }
  }

  async function handleJoinGame() {
    setError(null)
    const trimmedRoom = roomCode.trim().toUpperCase()
    const trimmedName = displayName.trim()
    if (!trimmedRoom || !trimmedName) {
      setError('Enter both a room code and your display name.')
      return
    }

    setBusy(true)
    try {
      const result = await joinGame(trimmedRoom, trimmedName)
      localStorage.setItem(`mafiamadness:player:${trimmedRoom}`, result.reconnect_token)
      localStorage.setItem(
        'mafiamadness:last_session',
        JSON.stringify({ kind: 'player', room: trimmedRoom }),
      )
      setActiveRoom(trimmedRoom)
      setLiveState(null)
      setScreen('playerLobby')
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to join the game.')
    } finally {
      setBusy(false)
    }
  }

  const godLiveState = isGodState(liveState) ? liveState : null
  const playerLiveState = isPlayerState(liveState) ? liveState : null

  function publicEventText(event: PublicGameEvent): { title: string; message: string } {
    const visiblePlayers = liveState
      ? isSpectatorState(liveState)
        ? liveState.active_players
        : liveState.players
      : []
    const targetName = typeof event.data.display_name === 'string'
      ? event.data.display_name
      : event.target_id
        ? visiblePlayers.find((player) => player.player_id === event.target_id)?.display_name ?? event.target_id
        : null
    if (event.event_type === 'PLAYER_JOINED') {
      return { title: 'PLAYER JOINED', message: `${targetName ?? 'A player'} joined the game.` }
    }
    if (event.event_type === 'PLAYER_ELIMINATED') {
      return { title: 'DAYTIME ELIMINATION', message: `${targetName ?? 'A player'} has been eliminated by the village vote.` }
    }
    if (event.event_type === 'PLAYER_KILLED') {
      const cause = typeof event.data.death_cause === 'string' ? event.data.death_cause : 'NIGHT_KILL'
      if (cause === 'SACRIFICE') {
        return { title: 'DAYTIME SACRIFICE', message: `${targetName ?? 'A player'} was sacrificed during the day.` }
      }
      if (cause === 'KING_ELIMINATION') {
        return { title: 'KING ELIMINATION', message: `${targetName ?? 'A player'} was eliminated by the King during the day.` }
      }
      if (cause === 'SUICIDE_BOMBER') {
        return { title: 'DEATH', message: `${targetName ?? 'A player'} died in a Suicide Bomber attack.` }
      }
      if (cause === 'DEATH_TRIGGER') {
        return { title: 'DEATH', message: `${targetName ?? 'A player'} died from a death-trigger effect.` }
      }
      if (cause === 'AUTOMATIC') {
        return { title: 'DEATH', message: `${targetName ?? 'A player'} died from an automatic effect.` }
      }
      return { title: 'NIGHT RESULTS', message: `${targetName ?? 'A player'} was killed during the night.` }
    }
    if (event.event_type === 'VICTORY_DECLARED') {
      const winner = typeof event.data.winner === 'string' ? event.data.winner : 'UNKNOWN'
      const label = winner === 'MAFIA_WIN' ? 'MAFIA WON' : winner === 'VILLAGER_WIN' ? 'VILLAGERS WON' : winner.replaceAll('_', ' ')
      return { title: 'GAME OVER', message: label }
    }
    if (event.event_type === 'DEAD_ROLES_REVEALED') {
      const roles = Array.isArray(event.data.dead_roles)
        ? event.data.dead_roles.map((role) => String(role).replaceAll('_', ' ')).join(', ')
        : 'No dead-role data available'
      return { title: 'SPEAKER REVEAL', message: `Dead roles revealed: ${roles || 'none'}.` }
    }
    if (event.event_type === 'PLAYER_RESURRECTED') {
      return { title: 'RESURRECTION', message: `${targetName ?? 'A player'} has returned to the game.` }
    }
    if (event.event_type === 'LAMB_ROLE_REVEAL') {
      const revealedRole = typeof event.data.revealed_role === 'string' ? event.data.revealed_role : 'unknown role'
      return { title: 'LAMB REVEAL', message: `${targetName ?? 'A player'} is revealed as ${revealedRole}.` }
    }
    if (event.event_type === 'PLAYER_LEFT') {
      return { title: 'PLAYER LEFT', message: `${targetName ?? 'A player'} left the game.` }
    }
    if (event.event_type === 'PLAYER_TRANSFORMED') {
      const newRole = typeof event.data.new_public_role === 'string' ? event.data.new_public_role : 'a new role'
      return { title: 'ROLE CHANGE', message: `${targetName ?? 'A player'} is now publicly revealed as ${newRole}.` }
    }
    if (event.event_type === 'ROUND_STARTED') {
      const round = typeof event.data.round_number === 'number' ? event.data.round_number : event.round_number
      return { title: 'ROUND STARTED', message: `Round ${round} has started.` }
    }
    if (event.event_type === 'ROUND_ENDED') {
      const round = typeof event.data.round_number === 'number' ? event.data.round_number : event.round_number
      return { title: 'ROUND ENDED', message: `Round ${round} has ended.` }
    }
    if (event.event_type === 'VOTE_STARTED') {
      const stage = typeof event.data.stage === 'string' ? event.data.stage.replaceAll('_', ' ') : 'current'
      return { title: 'VOTING STARTED', message: `${stage} voting has started.` }
    }
    if (event.event_type === 'VOTE_RESOLVED') {
      const stage = typeof event.data.stage === 'string' ? event.data.stage.replaceAll('_', ' ') : 'current'
      const requiresTieBreak = event.data.requires_tie_break === true
      if (requiresTieBreak) {
        return { title: 'VOTE TIED', message: `${stage} voting ended in a tie. A tie-break vote is required.` }
      }
      return { title: 'VOTE RESOLVED', message: `${stage} voting has been resolved.` }
    }
    if (event.event_type === 'ACTION_SUBMITTED') {
      return { title: 'ACTION SUBMITTED', message: 'A player submitted an action.' }
    }
    if (event.event_type === 'STATEMENT_SUBMITTED') {
      return { title: 'STATEMENT SUBMITTED', message: 'A player submitted a statement.' }
    }
    if (event.event_type === 'ROLE_ASSIGNED') {
      return { title: 'ROLES ASSIGNED', message: 'Player roles have been assigned.' }
    }
    if (event.event_type === 'HYPNOTIST_ROLE_REVEALED') {
      const revealedRole = typeof event.data.revealed_role === 'string' ? event.data.revealed_role : 'a role'
      return { title: 'HYPNOTIST REVEAL', message: `A hypnotized player revealed ${revealedRole}.` }
    }
    if (event.event_type === 'ACTION_BLOCKED') {
      return { title: 'ACTION BLOCKED', message: 'A player action was blocked.' }
    }
    return { title: event.event_type.replaceAll('_', ' '), message: `${event.event_type.replaceAll('_', ' ')} occurred.` }
  }

  const publicEvent = publicEvents[0] ?? null
  const publicEventDisplay = publicEvent ? publicEventText(publicEvent) : null

  useEffect(() => {
    if (!publicEvent) {
      setEventNotification(null)
      return
    }
    setEventNotification(publicEvent)
    const notificationDuration = publicEvent.event_type === 'DEAD_ROLES_REVEALED' ? 10000 : 4500
    const timer = window.setTimeout(() => {
      setPublicEvents((current) => current.slice(1))
    }, notificationDuration)
    return () => window.clearTimeout(timer)
  }, [publicEvent])

  return (
    <main className="app-shell">
      <div className="grain" />
      <header className="topbar">
        <button className="brand" onClick={goHome}>
          <span className="brand-mark">M</span>
          <span>MAFIA<span>MADNESS</span></span>
        </button>
        <div className="topbar-right">
          {(['godLobby', 'playerLobby'].includes(screen)) && (
            <span className={`connection ${socketConnected ? 'online' : 'offline'}`}>
              <i /> {socketConnected ? 'LIVE' : 'CONNECTING'}
            </span>
          )}
          <span className="build-label">ONLINE SOCIAL DEDUCTION</span>
        </div>
      </header>

      <section className="content">
        {eventNotification && publicEventDisplay && (
          <div className="public-event-notification" role="status" aria-live="polite">
            <div className="public-event-card">
              <span>{publicEventDisplay.title}</span>
              <strong>{publicEventDisplay.message}</strong>
            </div>
          </div>
        )}
        {screen === 'home' && (
          <div className="hero-screen">
            <div className="eyebrow">TRUST NO ONE</div>
            <h1>Every vote<br /><em>changes everything.</em></h1>
            <p className="hero-copy">Gather your players, assign the roles, survive the night, and find out who is lying.</p>
            <div className="home-actions">
              <button className="primary-button" onClick={() => { setError(null); setScreen('create') }}>Create Game</button>
              <button className="secondary-button" onClick={() => { setError(null); setScreen('join') }}>Join Game</button>
            </div>
            <div className="feature-row"><span>REAL-TIME</span><i /><span>ROLE-DRIVEN</span><i /><span>PLAYER vs PLAYER</span></div>
          </div>
        )}

        {screen === 'create' && (
          <div className="panel-screen compact">
            <button className="back-button" onClick={() => setScreen('home')}>← Back</button>
            <div className="eyebrow">GOD CONTROL</div>
            <h2>Create a game</h2>
            <p>Choose the ruleset. You will control the game from the God dashboard.</p>
            <div className="mode-grid">
              {(['normal', 'extended', 'turbo'] as GameMode[]).map((gameMode) => (
                <button key={gameMode} className={`mode-card ${mode === gameMode ? 'selected' : ''}`} onClick={() => setMode(gameMode)}>
                  <strong>{gameMode}</strong>
                  <span>{gameMode === 'normal' ? 'Classic MafiaMadness' : gameMode === 'extended' ? 'More roles and interactions' : 'Faster game flow'}</span>
                </button>
              ))}
            </div>
            {error && <div className="error-box">{error}</div>}
            <button className="primary-button full" disabled={busy} onClick={() => void handleCreateGame()}>{busy ? 'Creating…' : 'Create Game'}</button>
          </div>
        )}

        {screen === 'join' && (
          <div className="panel-screen compact">
            <button className="back-button" onClick={() => setScreen('home')}>← Back</button>
            <div className="eyebrow">PLAYER ENTRY</div>
            <h2>Join a game</h2>
            <p>Enter the room code given to you by the God.</p>
            <label>Room code
              <input value={roomCode} onChange={(event) => setRoomCode(event.target.value.toUpperCase())} placeholder="ABC123" maxLength={16} autoFocus />
            </label>
            <label>Display name
              <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder="Your name" maxLength={64} onKeyDown={(event) => { if (event.key === 'Enter') void handleJoinGame() }} />
            </label>
            {error && <div className="error-box">{error}</div>}
            <button className="primary-button full" disabled={busy} onClick={() => void handleJoinGame()}>{busy ? 'Joining…' : 'Join Game'}</button>
          </div>
        )}

        {screen === 'godLobby' && (!liveState || godLiveState) && (
          !godLiveState || godLiveState.phase === 'LOBBY' || godLiveState.phase === 'ROLE_ASSIGNMENT'
            ? <GodLobby state={godLiveState} roomCode={activeRoom} godToken={activeToken} error={error} busy={busy} onBack={goHome} onError={setError} onBusy={setBusy} onState={setLiveState} historyRefreshSignal={publicEvents.length} />
            : <GodGameScreen state={godLiveState} roomCode={activeRoom} godToken={activeToken} error={error} busy={busy} onBack={goHome} onError={setError} onBusy={setBusy} onState={setLiveState} historyRefreshSignal={publicEvents.length} />
        )}
        {screen === 'playerLobby' && isSpectatorState(liveState) && (
          <SpectatorScreen state={liveState} roomCode={activeRoom} onBack={goHome} error={error} />
        )}
        {screen === 'playerLobby' && (!liveState || playerLiveState) && (
          !playerLiveState || playerLiveState.phase === 'LOBBY' || playerLiveState.phase === 'ROLE_ASSIGNMENT'
            ? <PlayerLobby state={playerLiveState} roomCode={activeRoom} error={error} onBack={goHome} />
            : <PlayerGameScreen state={playerLiveState} roomCode={activeRoom} error={error} onBack={goHome} historyRefreshSignal={publicEvents.length} />
        )}
      </section>

      <footer className="footer">MAFIAMADNESS · THE NIGHT HAS JUST BEGUN</footer>
    </main>
  )
}

export default App

function LobbyHeader({ label, roomCode, phase }: { label: string; roomCode: string | null; phase?: string }) {
  return (
    <div className="lobby-heading">
      <div>
        <div className="eyebrow">{label}</div>
        <h2>{roomCode ?? '------'}</h2>
      </div>
      {phase && <div className="phase-badge">{phase.replaceAll('_', ' ')}</div>}
    </div>
  )
}

type RosterPlayer = {
  player_id: string
  display_name: string
  seat: number
  alive: boolean
  in_game: boolean
  connection_state?: string
  current_role?: string | null
  participant_type?: string
}

function PlayerList({
  players,
  privateView,
  compactSeats = false,
}: {
  players: RosterPlayer[]
  privateView: boolean
  compactSeats?: boolean
}) {
  return (
    <div className="player-list">
      {players.length === 0 && <div className="empty-state">No players in this section.</div>}
      {players.map((player, index) => (
        <div className="player-row" key={player.player_id}>
          <span className="seat">{String(compactSeats ? index + 1 : player.seat).padStart(2, '0')}</span>
          <span className="player-name">{player.display_name}</span>
          {privateView && (
            <>
              <span className={`player-status ${player.connection_state === 'CONNECTED' ? 'connected' : ''}`}>
                {player.connection_state === 'CONNECTED' ? 'ONLINE' : player.in_game ? 'IN GAME' : player.alive ? 'WAITING' : 'DEAD'}
              </span>
              <span className="player-role">{player.current_role ?? 'UNASSIGNED'}</span>
            </>
          )}
          <span className={`alive-dot ${player.alive && player.in_game ? 'alive' : 'dead'}`} />
        </div>
      ))}
    </div>
  )
}

function PlayerRosterSections({
  activePlayers,
  inactivePlayers,
  privateView,
}: {
  activePlayers: RosterPlayer[]
  inactivePlayers: RosterPlayer[]
  privateView: boolean
}) {
  return (
    <div className="roster-sections">
      <div className="roster-section">
        <div className="roster-section-heading">
          <span>ACTIVE / ALIVE</span>
          <strong>{activePlayers.length}</strong>
        </div>
        <PlayerList players={activePlayers} privateView={privateView} compactSeats />
      </div>
      <div className="roster-section roster-section-secondary">
        <div className="roster-section-heading">
          <span>DEAD / LATE JOINERS</span>
          <strong>{inactivePlayers.length}</strong>
        </div>
        <PlayerList players={inactivePlayers} privateView={privateView} />
      </div>
    </div>
  )
}

function LiveVotePanel({
  liveVotes,
  players,
}: {
  liveVotes: Array<{ voter_id: string; target_ids: string[] }>
  players: RosterPlayer[]
}) {
  if (!liveVotes.length) return null
  const name = (id: string) => players.find((player) => player.player_id === id)?.display_name ?? id

  return (
    <div className="vote-result live-vote-panel">
      <div className="vote-result-title">LIVE VOTES · WHO VOTED FOR WHOM</div>
      <div className="live-vote-list">
        {liveVotes.map((vote) => (
          <div className="live-vote-row" key={vote.voter_id}>
            <strong>{name(vote.voter_id)}</strong>
            <span>→ {vote.target_ids.map(name).join(', ') || 'No selection'}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

function GodLobby({
  state,
  roomCode,
  godToken,
  error,
  busy,
  onBack,
  onError,
  onBusy,
  onState,
}: {
  state: GodGameState | null
  roomCode: string | null
  godToken: string | null
  error: string | null
  busy: boolean
  onBack: () => void
  onError: (value: string | null) => void
  onBusy: (value: boolean) => void
  onState: (value: SetStateAction<LiveState | null>) => void
  historyRefreshSignal: number
}) {
  const [assignments, setAssignments] = useState<Record<string, string>>({})
  const [lateSelectedRoles, setLateSelectedRoles] = useState<Record<string, string>>({})
  const [lateUseHistory, setLateUseHistory] = useState<Record<string, boolean>>({})

  useEffect(() => {
    if (!state) return
    setAssignments((current) => {
      const next = { ...current }
      for (const player of state.players) {
        if (!next[player.player_id]) next[player.player_id] = player.current_role ?? ''
      }
      return next
    })
  }, [state?.players])

  const roleOptions = getRolesForMode((state?.mode ?? 'normal') as 'normal' | 'extended' | 'turbo')

  const committedUniqueRoleIds = useMemo(() => {
    const assigned = new Set<string>()
    for (const player of state?.players ?? []) {
      if (!player.in_game || !player.current_role) continue
      const role = roleOptions.find((candidate) => candidate.id === player.current_role)
      if (role?.unique) assigned.add(role.id)
    }
    return assigned
  }, [state?.players, roleOptions])

  const activePlayers = state?.players.filter((player) => player.participant_type === 'PLAYER' && player.in_game) ?? []

  function consumedUniqueIdsForAssignmentRow(rowPlayerId: string) {
    const consumed = new Set<string>()
    for (const player of activePlayers) {
      if (player.player_id === rowPlayerId) continue
      const roleId = assignments[player.player_id] ?? ''
      const role = roleOptions.find((candidate) => candidate.id === roleId)
      if (role?.unique) consumed.add(role.id)
    }
    for (const [spectatorId, roleId] of Object.entries(lateSelectedRoles)) {
      if (spectatorId === rowPlayerId) continue
      const role = roleOptions.find((candidate) => candidate.id === roleId)
      if (role?.unique) consumed.add(role.id)
    }
    return consumed
  }

  function applyLateSelectedRoles(next: Record<string, string>) {
    setLateSelectedRoles(next)
  }

  const lateSpectators = state?.players.filter((player) => player.participant_type === 'SPECTATOR') ?? []
  const assignmentRows: RoleAssignment[] = activePlayers.map((player) => ({
    player_id: player.player_id,
    role_id: assignments[player.player_id] ?? '',
  }))
  const assignedCount = assignmentRows.filter((assignment) => assignment.role_id).length
  const canStart = Boolean(state && state.player_count > 0 && state.phase === 'LOBBY')
  const canCommit = Boolean(state && state.phase === 'ROLE_ASSIGNMENT' && assignedCount === state.player_count)

  async function beginRoleAssignment() {
    if (!roomCode || !godToken) return
    onError(null)
    onBusy(true)
    try {
      await startRoleAssignment(roomCode, godToken)
    } catch (caught) {
      onError(caught instanceof Error ? caught.message : 'Unable to start role assignment.')
    } finally {
      onBusy(false)
    }
  }

  async function commitRoles() {
    if (!roomCode || !godToken || !canCommit) return
    onError(null)
    onBusy(true)
    try {
      const result = await setupRoles(roomCode, godToken, assignmentRows)
      onState((current) => current ? normalizeLiveState({ ...current, phase: result.phase, round_number: result.round_number, starting_core_players: result.starting_core_players } as LiveState) : current)
    } catch (caught) {
      onError(caught instanceof Error ? caught.message : 'Unable to assign roles.')
    } finally {
      onBusy(false)
    }
  }

  return (
    <div className="lobby-screen">
      <button className="back-button" onClick={onBack}>← Leave dashboard</button>
      <LobbyHeader label="GOD DASHBOARD · LOBBY" roomCode={roomCode} phase={state?.phase} />
      <div className="lobby-grid">
        <section className="lobby-card roster-card">
          <div className="card-heading"><span>PLAYERS</span><strong>{state?.player_count ?? 0} / {state?.max_players ?? '—'}</strong></div>
          <PlayerRosterSections
            activePlayers={state?.players.filter((player) => player.participant_type === 'PLAYER' && player.in_game && player.alive) ?? []}
            inactivePlayers={getGodInactivePlayers(state)}
            privateView
          />
        </section>
        <aside className="lobby-card control-card">
          <div className="card-heading"><span>GAME STATUS</span></div>
          {state && (
            <GodRemovePlayerPanel state={state} roomCode={roomCode} godToken={godToken} onRefresh={async () => {
              if (!roomCode || !godToken) return
              const refreshed = await getGodGameState(roomCode, godToken)
              onState(normalizeLiveState(refreshed))
            }} />
          )}
          <div className="stat-line"><span>Phase</span><strong>{state?.phase ?? 'LOADING'}</strong></div>
          <div className="stat-line"><span>Round</span><strong>{state?.round_number ?? '—'}</strong></div>
          <div className="stat-line"><span>Mode</span><strong>{state?.mode ?? '—'}</strong></div>
          {state?.phase === 'LOBBY' && (
            <>
              <div className="control-placeholder">When everyone is ready, begin role assignment. The backend will validate the transition.</div>
              <button className="primary-button full" disabled={!canStart || busy} onClick={() => void beginRoleAssignment()}>
                {busy ? 'Starting…' : 'Start Role Assignment'}
              </button>
            </>
          )}
          {state?.phase === 'ROLE_ASSIGNMENT' && (
            <>
              <div className="assignment-panel">
                <div className="assignment-summary"><span>ROLE ASSIGNMENT</span><strong>{assignedCount} / {state.player_count}</strong></div>
                {activePlayers.map((player) => (
                  <label className="assignment-row" key={player.player_id}>
                    <span><b>{String(player.seat).padStart(2, '0')}</b> {player.display_name}</span>
                    <select value={assignments[player.player_id] ?? ''} onChange={(event) => setAssignments((current) => ({ ...current, [player.player_id]: event.target.value }))}>
                      <option value="">Select role</option>
                      {(['VILLAGER', 'MAFIA', 'MAFIA_OUTSIDER', 'NEUTRAL'] as const).map((category) => {
                        const categoryRoles = roleOptions.filter((role) => role.category === category)
                        if (categoryRoles.length === 0) return null
                        return (
                          <optgroup key={category} label={category.replace('_', ' ')}>
                            {categoryRoles.map((role) => {
                              const consumedForRow = consumedUniqueIdsForAssignmentRow(player.player_id)
                              const alreadyAssigned = consumedForRow.has(role.id)
                              return (
                                <option key={role.id} value={role.id} disabled={role.unique && alreadyAssigned}>
                                  {role.label}{role.unique ? ' · UNIQUE' : ' · MULTIPLE'}{role.unique && alreadyAssigned ? ' · ASSIGNED' : ''}
                                </option>
                              )
                            })}
                          </optgroup>
                        )
                      })}
                    </select>
                  </label>
                ))}
              </div>
              <button className="primary-button full" disabled={!canCommit || busy} onClick={() => void commitRoles()}>
                {busy ? 'Applying…' : assignedCount === state.player_count ? 'Assign Roles & Start Round 0' : `Assign All Roles (${assignedCount}/${state.player_count})`}
              </button>
            </>
          )}
          {state && lateSpectators.length > 0 && (
            <LateJoinerGodPanel
              state={state!}
              spectators={lateSpectators}
              assignments={assignments}
              committedUniqueRoleIds={committedUniqueRoleIds}
              selectedRoles={lateSelectedRoles}
              onSelectedRolesChange={applyLateSelectedRoles}
              useHistory={lateUseHistory}
              onUseHistoryChange={setLateUseHistory}
              roomCode={roomCode}
              godToken={godToken}
              busy={busy}
              onError={onError}
              onBusy={onBusy}
            />
          )}
          {error && <div className="error-box">{error}</div>}
        </aside>
      </div>
    </div>
  )
}


function PhaseCard({ state, role }: { state: GodGameState | PlayerGameState; role?: string | null }) {
  const playerName = 'me' in state ? state.me.display_name : null
  return (
    <section className="lobby-card phase-card">
      <div className="card-heading"><span>CURRENT GAME</span><strong>ROUND {state.round_number}</strong></div>
      <div className="game-phase-title">{state.phase.replaceAll('_', ' ')}</div>
      {playerName && <div className="stat-line"><span>Your name</span><strong>{playerName}</strong></div>}
      <div className="stat-line"><span>Mode</span><strong>{state.mode}</strong></div>
      {role !== undefined && <div className="stat-line"><span>Your role</span><strong>{role ?? 'HIDDEN'}</strong></div>}
      <div className="control-placeholder">The game state is live. All phase changes are controlled by the God and synchronized to every connected player.</div>
    </section>
  )
}

function NightResolutionPanel({ state }: { state: GodGameState }) {
  const log = Array.isArray(state.night_resolution_log) ? state.night_resolution_log : []
  if (state.phase !== 'NIGHT' && log.length === 0) return null
  return (
    <div className="announcement-card">
      <strong>NIGHT RESOLUTION · GOD ONLY</strong>
      {log.length === 0 ? (
        <p>Night actions have not been resolved yet.</p>
      ) : (
        <div className="history-list">
          {log.map((entry, index) => {
            const isDeath = entry.entry_type === 'DEATH'
            const actor = typeof entry.actor_name === 'string' ? entry.actor_name : 'Unknown player'
            const action = typeof entry.power_id === 'string' ? entry.power_id : typeof entry.action_kind === 'string' ? entry.action_kind : 'Night result'
            const targets = Array.isArray(entry.target_names) ? entry.target_names.map(String).join(', ') : ''
            const message = typeof entry.message === 'string' ? entry.message : ''
            return (
              <div className="history-item" key={`${String(entry.actor_id ?? entry.victim_id ?? 'entry')}-${index}`}>
                <b>{isDeath ? 'DEATH' : action.replaceAll('_', ' ')}</b>
                <div>{isDeath ? `${String(entry.victim_name ?? 'A player')} · ${String(entry.cause ?? 'UNKNOWN').replaceAll('_', ' ')}` : `${actor}${targets ? ` → ${targets}` : ''} · ${String(entry.outcome ?? '').replaceAll('_', ' ')}`}</div>
                {message && <div className="history-detail">{message}</div>}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

function GrannySacrificeGodPanel({ roomCode, godToken, phase, onRefresh }: { roomCode: string | null; godToken: string | null; phase: string; onRefresh: () => Promise<void> }) {
  const [voteState, setVoteState] = useState<import('./api/games').GrannySacrificeVoteState | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  useEffect(() => {
    let cancelled = false
    async function load() {
      if (phase !== 'NIGHT' || !roomCode || !godToken) return
      try { const next = await getGodGrannySacrificeState(roomCode, godToken); if (!cancelled) setVoteState(next) } catch {}
    }
    void load(); const timer = window.setInterval(() => { void load() }, 3000)
    return () => { cancelled = true; window.clearInterval(timer) }
  }, [phase, roomCode, godToken])
  if (phase !== 'NIGHT' || !voteState?.pending || voteState.resolved) return null
  async function resolve() {
    if (!roomCode || !godToken) return
    setBusy(true); setMessage(null)
    try { const result = await resolveGrannySacrifice(roomCode, godToken); setMessage(result.reason); await onRefresh() }
    catch (caught) { setMessage(caught instanceof Error ? caught.message : 'Unable to resolve Granny sacrifice.') }
    finally { setBusy(false) }
  }
  return <div className="announcement-card">
    <strong>GRANNY SACRIFICE · GOD</strong>
    <p>{voteState.stage === 'TIE_BREAK' ? 'Tie-break vote required among the tied Group Mafia members.' : 'Group Mafia must choose one member to sacrifice.'}</p>
    <div className="vote-result">{Object.entries(voteState.vote_counts).map(([id, count]) => <div className="vote-candidate" key={id}>{voteState.group_members.find(p => p.player_id === id)?.display_name ?? id} · {count}</div>)}</div>
    <button className="primary-button full" disabled={busy || Object.keys(voteState.vote_counts).length === 0} onClick={() => void resolve()}>{busy ? 'Resolving…' : voteState.stage === 'TIE_BREAK' ? 'Resolve Tie-Break' : 'Resolve Sacrifice Vote'}</button>
    {message && <div className="control-placeholder">{message}</div>}
  </div>
}

function GodRemovePlayerPanel({ state, roomCode, godToken, onRefresh }: { state: GodGameState; roomCode: string | null; godToken: string | null; onRefresh: () => Promise<void> }) {
  const [playerId, setPlayerId] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const candidates = state.players.filter((player) => player.in_game && player.participant_type !== 'SPECTATOR' && player.player_id !== state.god_player_id)
  async function remove() {
    if (!roomCode || !godToken || !playerId) return
    const player = candidates.find((item) => item.player_id === playerId)
    if (!player || !window.confirm(`Remove ${player.display_name} from this game? This is not a death.`)) return
    setBusy(true); setMessage(null)
    try {
      await godRemovePlayer(roomCode, godToken, playerId)
      setPlayerId('')
      setMessage(`${player.display_name} was removed from the game.`)
      await onRefresh()
    } catch (caught) { setMessage(caught instanceof Error ? caught.message : 'Unable to remove player.') }
    finally { setBusy(false) }
  }
  return <div className="announcement-card">
    <strong>GOD · REMOVE PLAYER</strong>
    <p>Remove an active player at any phase. Removal is not a death and does not trigger death effects.</p>
    <label className="action-label"><span>Player</span><select value={playerId} onChange={(event) => setPlayerId(event.target.value)}><option value="">Choose player</option>{candidates.map((player) => <option key={player.player_id} value={player.player_id}>{player.display_name} · Seat {String(player.seat).padStart(2, '0')}</option>)}</select></label>
    <button className="secondary-button full" disabled={busy || !playerId} onClick={() => void remove()}>{busy ? 'Removing…' : 'Remove Player'}</button>
    {message && <div className="control-placeholder">{message}</div>}
  </div>
}

function GodGameScreen({
  state, roomCode, godToken, error, busy, onBack, onError, onBusy, onState, historyRefreshSignal,
}: {
  state: GodGameState
  roomCode: string | null
  godToken: string | null
  error: string | null
  busy: boolean
  onBack: () => void
  onError: (value: string | null) => void
  onBusy: (value: boolean) => void
  onState: (value: SetStateAction<LiveState | null>) => void
  historyRefreshSignal: number
}) {
  const phase = state.phase
  const interruption = state.day_interruption
  const [nightResolvedOverride, setNightResolvedOverride] = useState(false)
  const [lateSelectedRoles, setLateSelectedRoles] = useState<Record<string, string>>({})
  const [lateUseHistory, setLateUseHistory] = useState<Record<string, boolean>>({})

  const roleOptions = getRolesForMode(state.mode)

  const committedUniqueRoleIds = useMemo(() => {
    const assigned = new Set<string>()
    for (const player of state.players) {
      if (!player.in_game || !player.current_role) continue
      const role = roleOptions.find((candidate) => candidate.id === player.current_role)
      if (role?.unique) assigned.add(role.id)
    }
    return assigned
  }, [state.players, roleOptions])

  useEffect(() => {
    if (phase !== 'NIGHT') setNightResolvedOverride(false)
  }, [phase])

  const nightResolved = state.night_resolved || nightResolvedOverride

  async function refreshState() {
    if (!roomCode || !godToken) return
    try {
      const refreshed = await getGodGameState(roomCode, godToken)
      onState(normalizeLiveState(refreshed))
    } catch (caught) {
      onError(caught instanceof Error ? caught.message : 'Unable to refresh game state.')
    }
  }

  async function runTransition(action: (room: string, token: string) => Promise<unknown>, successMessage?: string) {
    if (!roomCode || !godToken) return
    onError(null)
    onBusy(true)
    try {
      await action(roomCode, godToken)
      if (successMessage) onError(null)
      await refreshState()
    } catch (caught) {
      onError(caught instanceof Error ? caught.message : 'Unable to advance the game.')
    } finally {
      onBusy(false)
    }
  }

  async function handleResolveNight() {
    if (!roomCode || !godToken) return
    onError(null)
    onBusy(true)
    try {
      await Promise.race([
        resolveNight(roomCode, godToken),
        new Promise<never>((_, reject) => window.setTimeout(() => reject(new Error('Night resolution is taking too long. The game state will be refreshed to check whether the night already resolved.')), 15000)),
      ])
      setNightResolvedOverride(true)
      await refreshState()
    } catch (caught) {
      try {
        await refreshState()
        // Refreshed backend state is authoritative. Batch 1 rolls back failed
        // night resolution, so a NIGHT state means it is safe to retry.
        const refreshed = await getGodGameState(roomCode, godToken)
        if (refreshed.phase !== 'NIGHT' || refreshed.night_resolved) {
          setNightResolvedOverride(true)
          onError(null)
          return
        }
      } catch {
        // Preserve the original error when state recovery also fails.
      }
      onError(caught instanceof Error ? caught.message : 'Unable to resolve night. The game state was refreshed; no partial night state was accepted.')
    } finally {
      onBusy(false)
    }
  }

  return (
    <div className="lobby-screen">
      <button className="back-button" onClick={onBack}>← Leave dashboard</button>
      <LobbyHeader label="GOD DASHBOARD · LIVE GAME" roomCode={roomCode} phase={phase} />
      <div className="lobby-grid">
        <section className="lobby-card roster-card">
          <div className="card-heading"><span>PLAYERS</span><strong>{state.player_count} / {state.max_players}</strong></div>
          <PlayerRosterSections
            activePlayers={state.players.filter((player) => player.participant_type === 'PLAYER' && player.in_game && player.alive)}
            inactivePlayers={getGodInactivePlayers(state)}
            privateView
          />
        </section>
        <aside className="lobby-card control-card">
          <PhaseCard state={state} />
          <NightResolutionPanel state={state} />
          <GodRemovePlayerPanel state={state} roomCode={roomCode} godToken={godToken} onRefresh={refreshState} />
          <GrannySacrificeGodPanel roomCode={roomCode} godToken={godToken} phase={phase} onRefresh={refreshState} />
          {phase === 'DAY' && (
            <DayVoteGodControls
              state={state}
              roomCode={roomCode}
              godToken={godToken}
              busy={busy}
              onError={onError}
              onBusy={onBusy}
              onState={onState}
              onRefresh={refreshState}
            />
          )}
          {phase === 'DAY' && state.round_number === 0 && !state.day_vote.active_stage && !state.day_result_pending && (
            <RoundZeroRolePanel
              state={state}
              roomCode={roomCode}
              godToken={godToken}
              busy={busy}
              onError={onError}
              onBusy={onBusy}
              onRefresh={refreshState}
            />
          )}
          {phase === 'DAY' && !state.day_result_pending && interruption?.pending && interruption.requests.length > 0 && (
            <DayInterruptionGodPanel state={state} roomCode={roomCode} godToken={godToken} busy={busy} onError={onError} onBusy={onBusy} onRefresh={refreshState} />
          )}
          {phase === 'NIGHT' && (
            <>
              <button className="primary-button full" disabled={busy || nightResolved} onClick={() => void handleResolveNight()}>
                {busy ? 'Resolving…' : nightResolved ? 'Night Resolved' : 'Resolve Night'}
              </button>
              <button className="secondary-button full" disabled={busy || !nightResolved} onClick={() => void runTransition(startMorning)}>
                {busy ? 'Advancing…' : 'Start Morning'}
              </button>
              <div className="control-placeholder">
                Resolve all submitted night actions first. When you are ready, start Morning to publish the night results.
              </div>
            </>
          )}
          {phase === 'MORNING' && (
            <button className="primary-button full" disabled={busy} onClick={() => void runTransition(startVictoryCheck)}>
              {busy ? 'Advancing…' : 'Start Victory Check'}
            </button>
          )}
          {phase === 'VICTORY_CHECK' && (
            <button className="primary-button full" disabled={busy} onClick={() => void runTransition(resolveVictoryCheck)}>
              {busy ? 'Checking…' : 'Resolve Victory Check'}
            </button>
          )}
          {phase === 'PAUSED' && <button className="primary-button full" disabled={busy} onClick={() => void runTransition(resumeGame)}>{busy ? 'Resuming…' : 'Resume Game'}</button>}
          {phase !== 'GAME_OVER' && phase !== 'CANCELLED' && phase !== 'PAUSED' && (
            <div className="god-secondary-controls">
              <button className="secondary-button full" disabled={busy} onClick={() => void runTransition(pauseGame)}>Pause Game</button>
              <div className="button-row">
                <button className="secondary-button" disabled={busy} onClick={() => void runTransition(endGame)}>End Game</button>
                {phase === 'LOBBY' && <button className="secondary-button danger" disabled={busy} onClick={() => void runTransition(cancelGame)}>Cancel</button>}
              </div>
            </div>
          )}
          {phase === 'GAME_OVER' && <div className="control-placeholder">The game has ended. All final state is preserved by the backend.</div>}
          {phase === 'CANCELLED' && <div className="control-placeholder">The game was cancelled.</div>}
          {state.players.some((player) => player.participant_type === 'SPECTATOR') && (
            <LateJoinerGodPanel
              state={state}
              spectators={state.players.filter((player) => player.participant_type === 'SPECTATOR')}
              assignments={{}}
              committedUniqueRoleIds={committedUniqueRoleIds}
              selectedRoles={lateSelectedRoles}
              onSelectedRolesChange={setLateSelectedRoles}
              useHistory={lateUseHistory}
              onUseHistoryChange={setLateUseHistory}
              roomCode={roomCode}
              godToken={godToken}
              busy={busy}
              onError={onError}
              onBusy={onBusy}
            />
          )}
          <HistoryPanel roomCode={roomCode} token={godToken} tokenKind="GOD" refreshSignal={historyRefreshSignal} />
          {error && <div className="error-box">{error}</div>}
        </aside>
      </div>
    </div>
  )
}


function RoundZeroRolePanel({ state, roomCode, godToken, busy, onError, onBusy, onRefresh }: {
  state: GodGameState
  roomCode: string | null
  godToken: string | null
  busy: boolean
  onError: (value: string | null) => void
  onBusy: (value: boolean) => void
  onRefresh: () => Promise<void>
}) {
  const roleOptions = getRolesForMode(state.mode)
  const activePlayers = state.players.filter((player) => player.participant_type === 'PLAYER' && player.in_game)
  const [assignments, setAssignments] = useState<Record<string, string>>(() =>
    Object.fromEntries(activePlayers.map((player) => [player.player_id, player.current_role ?? ''])),
  )

  useEffect(() => {
    setAssignments((current) => {
      const dirty = activePlayers.some(
        (player) => (current[player.player_id] ?? '') !== (player.current_role ?? ''),
      )
      if (dirty) return current
      return Object.fromEntries(
        activePlayers.map((player) => [player.player_id, player.current_role ?? '']),
      )
    })
  }, [state.players])

  function consumedUniqueIdsForRow(rowPlayerId: string) {
    const consumed = new Set<string>()
    for (const player of activePlayers) {
      if (player.player_id === rowPlayerId) continue
      const roleId = assignments[player.player_id] ?? ''
      const role = roleOptions.find((candidate) => candidate.id === roleId)
      if (role?.unique) consumed.add(role.id)
    }
    return consumed
  }

  const assignmentRows: RoleAssignment[] = activePlayers.map((player) => ({
    player_id: player.player_id,
    role_id: assignments[player.player_id] ?? '',
  }))
  const assignedCount = assignmentRows.filter((assignment) => assignment.role_id).length
  const changed = activePlayers.some((player) => (assignments[player.player_id] ?? '') !== (player.current_role ?? ''))

  async function save() {
    if (!roomCode || !godToken || !changed || assignedCount !== activePlayers.length) return
    onError(null); onBusy(true)
    try {
      await updateRoundZeroRoles(roomCode, godToken, assignmentRows)
      await onRefresh()
    } catch (caught) {
      onError(caught instanceof Error ? caught.message : 'Unable to update Round 0 roles.')
    } finally {
      onBusy(false)
    }
  }

  return (
    <div className="day-vote-panel">
      <div className="action-heading"><span>ROUND 0 ROLE MANAGEMENT</span><strong>{assignedCount}/{activePlayers.length}</strong></div>
      <div className="control-placeholder">The God may swap active roles during the Round 0 discussion window. The Mafia+Villager core size must remain unchanged. Role changes close once daytime voting starts.</div>
      {activePlayers.map((player) => {
        const consumed = consumedUniqueIdsForRow(player.player_id)
        return (
          <label className="assignment-row" key={player.player_id}>
            <span><b>{String(player.seat).padStart(2, '0')}</b> {player.display_name}</span>
            <select value={assignments[player.player_id] ?? ''} disabled={busy} onChange={(event) => setAssignments((current) => ({ ...current, [player.player_id]: event.target.value }))}>
              <option value="">Select role</option>
              {(['VILLAGER', 'MAFIA', 'MAFIA_OUTSIDER', 'NEUTRAL'] as const).map((category) => {
                const categoryRoles = roleOptions.filter((role) => role.category === category)
                if (!categoryRoles.length) return null
                return <optgroup key={category} label={category.replace('_', ' ')}>
                  {categoryRoles.map((role) => {
                    const alreadyAssigned = role.unique && consumed.has(role.id)
                    return <option key={role.id} value={role.id} disabled={alreadyAssigned}>{role.label}{role.unique ? ' · UNIQUE' : ' · MULTIPLE'}{alreadyAssigned ? ' · ASSIGNED' : ''}</option>
                  })}
                </optgroup>
              })}
            </select>
          </label>
        )
      })}
      <button className="primary-button full" disabled={busy || !changed || assignedCount !== activePlayers.length} onClick={() => void save()}>
        {busy ? 'Saving…' : changed ? 'Save Round 0 Roles' : 'Roles Unchanged'}
      </button>
    </div>
  )
}


function DayInterruptionGodPanel({ state, roomCode, godToken, busy, onError, onBusy, onRefresh }: { state: GodGameState; roomCode:string|null; godToken:string|null; busy:boolean; onError:(v:string|null)=>void; onBusy:(v:boolean)=>void; onRefresh:()=>Promise<void> }) {
  const requests = state.day_interruption?.requests ?? []
  const name = (id:string) => state.players.find(p=>p.player_id===id)?.display_name ?? id
  async function choose(id:string) {
    if (!roomCode || !godToken) return
    onError(null); onBusy(true)
    try { await resolveDayInterruption(roomCode,godToken,id); await onRefresh() }
    catch (e) { onError(e instanceof Error ? e.message : 'Unable to resolve daytime interruption.') }
    finally { onBusy(false) }
  }
  return <div className="day-vote-panel">
    <div className="action-heading"><span>DAY INTERRUPTION</span><strong>GOD DECISION</strong></div>
    <div className="control-placeholder">Multiple accepted daytime powers are competing. Select the interruption that should resolve.</div>
    {requests.map(r => <button key={r.request_id} className="action-kind-card" disabled={busy} onClick={() => void choose(r.request_id)}><strong>{r.kind.replaceAll('_',' ')}</strong><span>{name(r.actor_id)} → {name(r.target_id)}</span></button>)}
  </div>
}


function DayVoteGodControls({
  state, roomCode, godToken, busy, onError, onBusy, onState, onRefresh,
}: {
  state: GodGameState
  roomCode: string | null
  godToken: string | null
  busy: boolean
  onError: (value: string | null) => void
  onBusy: (value: boolean) => void
  onState: (value: SetStateAction<LiveState | null>) => void
  onRefresh: () => Promise<void>
}) {
  const vote = state.day_vote
  const stage = vote.active_stage

  async function runVoteAction(action: (room: string, token: string) => Promise<unknown>) {
    if (!roomCode || !godToken) return
    onError(null)
    onBusy(true)
    try {
      await action(roomCode, godToken)
      await onRefresh()
    } catch (caught) {
      onError(caught instanceof Error ? caught.message : 'Unable to control daytime voting.')
    } finally {
      onBusy(false)
    }
  }

  async function complete(stageToComplete: VoteStage) {
    if (!roomCode || !godToken) return
    onError(null)
    onBusy(true)
    try {
      // The backend completion endpoint is the single authoritative
      // transaction for Final/Tie-Break completion: it resolves the active
      // vote and applies the elimination. The backend pauses in DAY so the
      // public elimination result can be seen before the God starts Night.
      // Do not call resolve_final/resolve_tie_break first; those endpoints
      // close the active stage, so a second resolution attempt would produce
      // "Final voting is not the active voting stage".
      await completeDayVote(roomCode, godToken, stageToComplete)
      await onRefresh()
    } catch (caught) {
      // A tied Final vote is intentionally returned as a 409 by the backend
      // after it transitions the runtime state to TIE_BREAK. Refreshing here
      // makes that state visible instead of treating it as a fatal UI error.
      try {
        const refreshed = await getGodGameState(roomCode, godToken)
        onState(normalizeLiveState(refreshed))
        if (
          stageToComplete === 'FINAL'
          && refreshed.day_vote.active_stage === 'TIE_BREAK'
        ) {
          return
        }
      } catch {
        // Fall through to the original error if authoritative refresh fails.
      }
      onError(caught instanceof Error ? caught.message : 'Unable to complete daytime voting.')
    } finally {
      onBusy(false)
    }
  }

  const playerName = (playerId: string) =>
    state.players.find((player) => player.player_id === playerId)?.display_name ?? playerId

  if (state.day_result_pending) {
    return (
      <div className="day-vote-panel">
        <div className="action-heading"><span>DAY RESULT</span><strong>ELIMINATION COMPLETE</strong></div>
        <div className="control-placeholder">The daytime elimination has been announced to all players. Review the result, then start the Night phase.</div>
        <button className="primary-button full" disabled={busy} onClick={() => void runVoteAction(startNight)}>
          {busy ? 'Starting Night…' : 'Continue to Night'}
        </button>
      </div>
    )
  }

  return (
    <div className="day-vote-panel">
      <div className="action-heading">
        <span>DAY VOTING</span>
        <strong>{stage ? stage.replace('_', ' ') : 'NOT STARTED'}</strong>
      </div>
      <LiveVotePanel liveVotes={vote.live_votes ?? []} players={state.players} />

      {!stage && vote.top_group_ids.length === 0 && (
        <button className="primary-button full" disabled={busy} onClick={() => void runVoteAction(startDayVoteTopGroup)}>
          {busy ? 'Starting…' : 'Start Top Group Voting'}
        </button>
      )}

      {stage === 'TOP_GROUP' && (
        <>
          <div className="control-placeholder">
            Players are voting for the Top Group. Resolve the vote when everyone has voted.
          </div>
          <button className="primary-button full" disabled={busy} onClick={() => void runVoteAction(resolveDayVoteTopGroup)}>
            {busy ? 'Resolving…' : 'Resolve Top Group'}
          </button>
        </>
      )}

      {!stage && vote.top_group_ids.length > 0 && (
        <>
          <div className="vote-result">
            <div className="vote-result-title">TOP GROUP</div>
            <div className="vote-candidate-list">
              {vote.top_group_ids.map((id) => (
                <div className="vote-candidate" key={id}>{playerName(id)}</div>
              ))}
            </div>
          </div>
          <button className="primary-button full" disabled={busy} onClick={() => void runVoteAction(startDayVoteFinal)}>
            {busy ? 'Starting…' : 'Start Final Voting'}
          </button>
        </>
      )}

      {stage === 'FINAL' && (
        <>
          <div className="control-placeholder">
            Final voting is active. Resolve it to either complete the day or open a Tie-Break.
          </div>
          {vote.final_candidate_ids.length > 0 && (
            <div className="vote-result">
              <div className="vote-result-title">FINAL CANDIDATES</div>
              <div className="vote-candidate-list">
                {vote.final_candidate_ids.map((id) => (
                  <div className="vote-candidate" key={id}>{playerName(id)}</div>
                ))}
              </div>
            </div>
          )}
          <button className="primary-button full" disabled={busy} onClick={() => void complete('FINAL')}>
            {busy ? 'Resolving…' : 'Resolve Final Vote'}
          </button>
        </>
      )}

      {stage === 'TIE_BREAK' && (
        <>
          <div className="control-placeholder">
            Final voting tied. Tie-Break voting is now active. Players can submit or change their Tie-Break vote.
          </div>
          <div className="vote-result">
            <div className="vote-result-title">TIE-BREAK CANDIDATES</div>
            <div className="vote-candidate-list">
              {vote.tie_break_candidate_ids.map((id) => (
                <div className="vote-candidate" key={id}>{playerName(id)}</div>
              ))}
            </div>
          </div>
          <button className="primary-button full" disabled={busy} onClick={() => void complete('TIE_BREAK')}>
            {busy ? 'Resolving…' : 'Resolve Tie-Break'}
          </button>
        </>
      )}

      {stage === null && vote.top_group_ids.length === 0 && vote.final_candidate_ids.length === 0 && vote.tie_break_candidate_ids.length === 0 && (
        <div className="power-meta">No voting stage is active.</div>
      )}

      {stage && (
        <div className="power-meta">
          {stage === 'TOP_GROUP' && 'Players vote among all living players.'}
          {stage === 'FINAL' && 'Players vote among the Top Group candidates.'}
          {stage === 'TIE_BREAK' && 'Players vote among the tied Final candidates.'}
        </div>
      )}
    </div>
  )
}

const TARGETLESS_POWERS = new Set(['dead_role_request', 'silence_day', 'fake_role_reveal'])
const DEAD_TARGET_POWERS = new Set(['resurrect', 'copy_dead_villager', 'copy_dead_group_mafia', 'inspect_dead_role'])

// Centralized phase metadata prevents role additions from being omitted from the UI.
const POWER_PHASE: Record<string, 'DAY' | 'NIGHT' | 'DAY_INTERRUPT'> = {
  reveal_role: 'DAY',
  resurrect: 'DAY',
  replace_final_vote_slot: 'DAY',
  king_elimination: 'DAY_INTERRUPT',
  suicide_bomber: 'DAY_INTERRUPT',
}
const NON_NIGHT_ACTIVE_POWERS = new Set(Object.entries(POWER_PHASE).filter(([, phase]) => phase !== 'NIGHT').map(([id]) => id))

const SPECIAL_TARGET_COUNTS: Record<string, number> = {
  restrict_day_candidates: 2,
  redirect: 2,
}

type PlayerActionSelection = {
  actionKind: ActionKind
  powerId: string | null
  targetIds: string[]
  metadata: JsonObject
}

function formatPowerLabel(powerId: string) {
  return powerId
    .split('_')
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ')
}

function powerUses(power: JsonValue): string {
  if (!power || Array.isArray(power) || typeof power !== 'object') return ''
  const value = power as JsonObject
  return typeof value.uses_remaining === 'number' ? ` · ${value.uses_remaining} left` : ''
}

function powerEnabled(power: JsonValue): boolean {
  if (!power || Array.isArray(power) || typeof power !== 'object') return false
  const value = power as JsonObject
  return value.kind === 'ACTIVE' && value.enabled !== false && (
    typeof value.uses_remaining !== 'number' || value.uses_remaining > 0
  )
}

function isPowerAvailableInPhase(powerId: string, phase: string): boolean {
  const configuredPhase = POWER_PHASE[powerId]
  if (phase === 'DAY') return configuredPhase === 'DAY' || configuredPhase === 'DAY_INTERRUPT'
  if (phase === 'NIGHT') return configuredPhase === undefined || configuredPhase === 'NIGHT'
  return false
}

function targetCountForPower(powerId: string | null, _metadata: JsonObject): number {
  if (!powerId) return 1
  if (SPECIAL_TARGET_COUNTS[powerId]) return SPECIAL_TARGET_COUNTS[powerId]
  if (powerId === 'steal_power' || powerId === 'control_power') {
    return 1
  }
  return TARGETLESS_POWERS.has(powerId) ? 0 : 1
}

function selectedBorrowedPower(selection: PlayerActionSelection): string | null {
  const key = selection.powerId === 'steal_power' ? 'stolen_power_id' : selection.powerId === 'control_power' ? 'controlled_power_id' : null
  const value = key ? selection.metadata[key] : null
  return typeof value === 'string' ? value : null
}

function BorrowedPowerTargetPicker({
  state,
  selectedPower,
  metadata,
  setMetadata,
  disabled = false,
}: {
  state: PlayerGameState
  selectedPower: string
  metadata: JsonObject
  setMetadata: (metadata: JsonObject) => void
  disabled?: boolean
}) {
  if (!selectedPower) return null
  const key = metadata.stolen_power_id ? 'stolen_target_ids' : 'controlled_target_ids'
  const selected = Array.isArray(metadata[key])
    ? metadata[key].filter((value): value is string => typeof value === 'string')
    : []
  const count = targetCountForPower(selectedPower, {})
  if (count === 0) return <div className="power-meta">The borrowed power requires no additional target.</div>
  const deadAllowed = DEAD_TARGET_POWERS.has(selectedPower)
  const candidates = state.players.filter((player) => player.in_game && (deadAllowed ? true : player.alive))

  function change(event: ChangeEvent<HTMLSelectElement>) {
    const values = Array.from(event.target.selectedOptions).map((option) => option.value).slice(0, count)
    setMetadata({ ...metadata, [key]: values })
  }

  return (
    <label className="action-label">
      <span>Borrowed power target{count > 1 ? `s (choose ${count})` : ''}</span>
      <select multiple value={selected} disabled={disabled} onChange={change} size={Math.min(6, Math.max(2, candidates.length))}>
        {candidates.map((player) => <option key={player.player_id} value={player.player_id}>{player.display_name}</option>)}
      </select>
    </label>
  )
}

function GrannySacrificeVotePanel({ state, roomCode }: { state: PlayerGameState; roomCode: string | null }) {
  const reconnectToken = roomCode ? localStorage.getItem(`mafiamadness:player:${roomCode}`) : null
  const [voteState, setVoteState] = useState<import('./api/games').GrannySacrificeVoteState | null>(null)
  const [targetId, setTargetId] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const eligible = state.me.team === 'GROUP_MAFIA' && state.me.alive && state.me.in_game
  useEffect(() => {
    let cancelled = false
    async function load() {
      if (!eligible || state.phase !== 'NIGHT' || !roomCode || !reconnectToken) return
      try {
        const next = await getGrannySacrificeState(roomCode, reconnectToken)
        if (!cancelled && next.pending) {
          setVoteState(next)
          if (!isInteractiveControlFocused()) setTargetId(next.own_vote_target_id ?? '')
          setError(null)
        }
      } catch (caught) { if (!cancelled) setError(caught instanceof Error ? caught.message : 'Unable to load the Granny sacrifice vote.') }
    }
    void load()
    const timer = window.setInterval(() => { void load() }, 3000)
    return () => { cancelled = true; window.clearInterval(timer) }
  }, [eligible, state.phase, state.round_number, roomCode, reconnectToken])
  if (!eligible || state.phase !== 'NIGHT' || !voteState?.pending || voteState.resolved) return null
  async function castVote() {
    if (!roomCode || !reconnectToken || !targetId || !voteState) return
    setBusy(true); setError(null)
    try { const next = await submitGrannySacrificeVote(roomCode, reconnectToken, voteState.stage, targetId); setVoteState(next); setTargetId(next.own_vote_target_id ?? targetId) }
    catch (caught) { setError(caught instanceof Error ? caught.message : 'Unable to submit the Granny sacrifice vote.') }
    finally { setBusy(false) }
  }
  return <div className="day-vote-panel">
    <div className="action-heading"><span>GRANNY RETALIATION · PRIVATE</span><strong>{voteState.stage.replace('_', ' ')}</strong></div>
    <div className="control-placeholder">Granny was killed by Group Mafia. Living Group Mafia members must vote for one of their own to be sacrificed.</div>
    <label className="action-label"><span>{voteState.stage === 'TIE_BREAK' ? 'Tie-break sacrifice' : 'Choose sacrifice'}</span><select value={targetId} onChange={event => setTargetId(event.target.value)}><option value="">Choose player</option>{voteState.target_players.map(player => <option key={player.player_id} value={player.player_id}>{player.display_name} · Seat {String(player.seat).padStart(2, '0')}</option>)}</select></label>
    <button className="primary-button full" disabled={busy || !targetId} onClick={() => void castVote()}>{busy ? 'Submitting…' : 'Submit / Change Sacrifice Vote'}</button>
    {Object.keys(voteState.vote_counts).length > 0 && <div className="vote-result"><div className="vote-result-title">CURRENT SACRIFICE VOTES</div>{Object.entries(voteState.vote_counts).map(([id, count]) => <div className="vote-candidate" key={id}>{state.players.find(p => p.player_id === id)?.display_name ?? id} · {count}</div>)}</div>}
    {error && <div className="error-box">{error}</div>}
  </div>
}

function GroupMafiaVotePanel({ state, roomCode }: { state: PlayerGameState; roomCode: string | null }) {
  const reconnectToken = roomCode ? localStorage.getItem(`mafiamadness:player:${roomCode}`) : null
  const [voteState, setVoteState] = useState<import('./api/games').MafiaVoteState | null>(null)
  const [targetId, setTargetId] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const isGroupMafia = state.me.team === 'GROUP_MAFIA' && state.me.alive && state.me.in_game
  useEffect(() => {
    let cancelled = false
    async function load() {
      if (!isGroupMafia || state.phase !== 'NIGHT' || state.night_resolved || !roomCode || !reconnectToken) return
      try {
        const next = await getMafiaVoteState(roomCode, reconnectToken)
        if (!cancelled) {
          setVoteState(next)
          if (!isInteractiveControlFocused()) setTargetId(next.own_vote_target_id ?? '')
          setError(null)
        }
      } catch (caught) { if (!cancelled) setError(caught instanceof Error ? caught.message : 'Unable to load the Group Mafia vote.') }
    }
    void load()
    const timer = window.setInterval(() => { void load() }, 3000)
    return () => { cancelled = true; window.clearInterval(timer) }
  }, [isGroupMafia, state.phase, state.round_number, state.night_resolved, roomCode, reconnectToken])
  if (!isGroupMafia || state.phase !== 'NIGHT') return null
  if (state.night_resolved) {
    return <div className="day-vote-panel"><div className="action-heading"><span>GROUP MAFIA · PRIVATE CHANNEL</span><strong>NIGHT RESOLVED</strong></div><div className="control-placeholder">The God has already resolved this night. The group kill can no longer be changed this round.</div></div>
  }
  async function castVote() {
    if (!roomCode || !reconnectToken || !targetId || !voteState) return
    setBusy(true); setError(null)
    try { const next = await submitMafiaVote(roomCode, reconnectToken, voteState.stage, targetId); setVoteState(next); setTargetId(next.own_vote_target_id ?? targetId) }
    catch (caught) { setError(caught instanceof Error ? caught.message : 'Unable to submit the Group Mafia vote.') }
    finally { setBusy(false) }
  }
  const candidateIds = new Set(voteState?.target_players.map(player => player.player_id) ?? [])
  const candidates = state.players.filter(player => candidateIds.has(player.player_id) && player.alive && player.in_game)
  return <div className="day-vote-panel">
    <div className="action-heading"><span>GROUP MAFIA · PRIVATE CHANNEL</span><strong>{voteState?.stage.replace('_', ' ') ?? 'LOADING'}</strong></div>
    <div className="control-placeholder">Only Group Mafia can see this panel. Discuss the target in your private Mafia channel/Discord, then each living Group Mafia member submits the collective target here. The God resolves the final group choice.</div>
    {voteState && <div className="power-meta">Living Group Mafia: {voteState.group_members.length} · Your vote: {voteState.own_vote_target_id ? (state.players.find(p => p.player_id === voteState.own_vote_target_id)?.display_name ?? 'Submitted') : 'Not submitted'}</div>}
    {voteState && <label className="action-label"><span>{voteState.stage === 'TIE_BREAK' ? 'Tie-break target' : 'Collective kill target'}</span><select value={targetId} onChange={event => setTargetId(event.target.value)}><option value="">Choose target</option>{candidates.map(player => <option key={player.player_id} value={player.player_id}>{player.display_name} · Seat {String(player.seat).padStart(2, '0')}</option>)}</select></label>}
    <button className="primary-button full" disabled={busy || !targetId || !voteState} onClick={() => void castVote()}>{busy ? 'Submitting…' : 'Submit / Change Mafia Vote'}</button>
    {voteState && Object.keys(voteState.vote_counts).length > 0 && <div className="vote-result"><div className="vote-result-title">CURRENT GROUP VOTES</div>{Object.entries(voteState.vote_counts).map(([id, count]) => <div className="vote-candidate" key={id}>{state.players.find(p => p.player_id === id)?.display_name ?? id} · {count}</div>)}</div>}
    {error && <div className="error-box">{error}</div>}
  </div>
}

function PlayerActionPanel({ state, roomCode }: { state: PlayerGameState; roomCode: string | null }) {
  const [selection, setSelection] = useState<PlayerActionSelection>({
    actionKind: 'NIGHT_POWER',
    powerId: null,
    targetIds: [],
    metadata: {},
  })
  const [submitted, setSubmitted] = useState<string | null>(null)
  const [actionMessage, setActionMessage] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionBusy, setActionBusy] = useState(false)

  const reconnectToken = roomCode ? localStorage.getItem(`mafiamadness:player:${roomCode}`) : null
  const me = state.me
  const phase = state.phase
  const activePowers = Object.entries(me.powers && typeof me.powers === 'object' ? me.powers : {}).filter(([, value]) => powerEnabled(value))
  const phasePowers = activePowers.filter(([id]) => {
    if (!isPowerAvailableInPhase(id, phase)) return false
    if (id === 'replace_final_vote_slot') return phase === 'DAY' && state.day_vote.active_stage === null && state.day_vote.top_group_ids.includes(me.player_id) && !state.day_vote.survivor_replacement_used
    return true
  })
  const powerId = selection.powerId
  const borrowedPower = selectedBorrowedPower(selection)
  const requiredTargets = targetCountForPower(powerId, selection.metadata)

  useEffect(() => {
    setSelection((current) => ({ ...current, targetIds: [], metadata: {} }))
    setSubmitted(null)
    setActionMessage(null)
    setActionError(null)
  }, [phase, state.round_number])

  function choosePower(id: string) {
    const actionKind: ActionKind = id === 'group_mafia_kill'
      ? 'GROUP_MAFIA_KILL'
      : (id === 'reveal_role' || id === 'resurrect' || id === 'replace_final_vote_slot')
      ? 'DAY_POWER'
      : id === 'king_elimination'
        ? 'KING_ELIMINATION'
        : id === 'suicide_bomber'
          ? 'SUICIDE_BOMBER'
          : 'NIGHT_POWER'
    setSelection({ actionKind, powerId: id, targetIds: [], metadata: {} })
    setSubmitted(null)
    setActionMessage(null)
    setActionError(null)
  }

  function chooseTargets(values: string[]) {
    setSelection((current) => ({ ...current, targetIds: values.slice(0, requiredTargets) }))
  }

  function legalTargets(): PlayerGameState['players'] {
    const effective = borrowedPower ?? powerId
    const deadAllowed = effective !== null && DEAD_TARGET_POWERS.has(effective)
    // Backend forbids self-targeting for these roles and powers. Role-hidden
    // restrictions (King/Joker/Group-Mafia targets) cannot be known client-side
    // and remain enforced by the backend.
    const forbidsSelf = effective !== null && (
      effective === 'king_elimination'
      || effective === 'suicide_bomber'
      || effective === 'group_mafia_kill'
      || (effective === 'protect' && me.current_role === 'secret_service')
      || effective === 'steal_power'
      || effective === 'control_power'
    )
    return state.players.filter((player) => {
      if (!player.in_game) return false
      if (!deadAllowed && !player.alive) return false
      if (effective === 'resurrect' && player.alive) return false
      if ((effective === 'copy_dead_villager' || effective === 'copy_dead_group_mafia' || effective === 'inspect_dead_role') && player.alive) return false
      if (effective === 'assassin_kill' && (Array.isArray(me.known_group_mafia_ids) ? me.known_group_mafia_ids : []).includes(player.player_id)) return false
      if (effective === 'replace_final_vote_slot') {
        // Survivor may replace their Final-vote slot with any living player,
        // including themselves. Eligibility is enforced by the backend.
        if (!player.alive || !player.in_game) return false
      }
      if (forbidsSelf && player.player_id === me.player_id) return false
      return true
    })
  }

  async function submitAction() {
    if (!roomCode || !reconnectToken || !powerId) return
    const targetIds = selection.targetIds
    if (requiredTargets !== targetIds.length) {
      setActionError(`Choose exactly ${requiredTargets} target${requiredTargets === 1 ? '' : 's'}.`)
      return
    }

    if ((powerId === 'steal_power' || powerId === 'control_power') && !borrowedPower) {
      setActionError('Choose the power you want to borrow/control.')
      return
    }

    if (powerId === 'fake_role_reveal' && !selection.metadata.fake_role_id) {
      setActionError('Choose a fake role.')
      return
    }

    if (powerId === 'steal_power' || powerId === 'control_power') {
      const key = powerId === 'steal_power' ? 'stolen_target_ids' : 'controlled_target_ids'
      const borrowedTargets = Array.isArray(selection.metadata[key]) ? selection.metadata[key] as string[] : []
      const borrowedCount = borrowedPower ? targetCountForPower(borrowedPower, {}) : 0
      if (borrowedTargets.length !== borrowedCount) {
        setActionError(`Choose exactly ${borrowedCount} borrowed-power target${borrowedCount === 1 ? '' : 's'}.`)
        return
      }
    }

    setActionError(null)
    setActionBusy(true)
    try {
      if (powerId === 'replace_final_vote_slot') {
        const result = await submitSurvivorReplacement(roomCode, reconnectToken, targetIds[0])
        setSubmitted('DAY_POWER · Replace Final Vote Slot')
        const original = new Set(result.original_candidate_ids)
        const final = new Set(result.final_candidate_ids)
        const changed = original.size !== final.size || [...original].some((candidateId) => !final.has(candidateId))
        const replacementName = state.players.find((player) => player.player_id === result.replacement_id)?.display_name ?? 'the selected player'
        setActionMessage(
          changed
            ? `Your Final Vote slot was replaced by ${replacementName}.`
            : 'Your Survivor replacement power was used, but the Final Vote candidates remain unchanged.',
        )
        setActionError(null)
      } else {
        const result = await submitPlayerAction(
          roomCode,
          reconnectToken,
          selection.actionKind,
          ['KING_ELIMINATION', 'SUICIDE_BOMBER', 'GROUP_MAFIA_KILL'].includes(selection.actionKind) ? null : powerId,
          targetIds,
          selection.metadata,
        )
        if (result.outcome === 'SUCCESS') {
          setSubmitted(`${result.action_kind}${result.power_id ? ` · ${formatPowerLabel(result.power_id)}` : ''}`)
          setActionMessage(result.message ?? null)
          setActionError(null)
        } else {
          setSubmitted(null)
          setActionMessage(null)
          setActionError(result.message ?? `Action ${result.outcome.toLowerCase().replace('_', ' ')} by the backend.`)
        }
      }
    } catch (caught) {
      setActionError(caught instanceof Error ? caught.message : 'Unable to submit the action.')
      setActionMessage(null)
    } finally {
      setActionBusy(false)
    }
  }

  if (!['DAY', 'NIGHT'].includes(phase) || !me.alive || !me.in_game) return null

  const nightResolved = phase === 'NIGHT' && state.night_resolved

  const targets = legalTargets()

  return (
    <div className="night-action-panel">
      <div className="action-heading">
        <span>{phase === 'DAY' ? 'DAY ACTIONS' : 'NIGHT ACTIONS'}</span>
        <strong>{me.current_role ?? 'ROLE HIDDEN'}</strong>
      </div>

      {me.current_role === 'assassin' && Array.isArray(me.known_group_mafia_ids) && me.known_group_mafia_ids.length > 0 && (
        <div className="power-meta">
          <strong>Known Group Mafia (private)</strong>: {me.known_group_mafia_ids.map((id) => state.players.find((player) => player.player_id === id)?.display_name ?? id).join(', ')}
        </div>
      )}

      {nightResolved && (
        <div className="control-placeholder">The God has already resolved this night. Night powers can no longer be submitted this round.</div>
      )}

      {!nightResolved && phasePowers.length > 0 && (
        <label className="action-label">
          <span>Power</span>
          <select value={powerId ?? ''} disabled={submitted !== null} onChange={(event) => event.target.value ? choosePower(event.target.value) : setSelection({ actionKind: 'NIGHT_POWER', powerId: null, targetIds: [], metadata: {} })}>
            <option value="">Choose a power</option>
            {phasePowers.map(([id, value]) => <option key={id} value={id}>{formatPowerLabel(id)}{powerUses(value)}</option>)}
          </select>
        </label>
      )}

      {!nightResolved && powerId && (
        <>
          <div className="action-description">
            {powerId === 'king_elimination' && 'Choose a living player. The King creates a daytime interruption request.'}
            {powerId === 'suicide_bomber' && 'Choose a living player. The Suicide Bomber creates a daytime interruption request.'}
            {powerId === 'reveal_role' && 'Choose a living player whose current role will be publicly revealed.'}
             {powerId === 'replace_final_vote_slot' && 'If you are in the Top Group, replace your Final-vote slot with any living player. You may select yourself; the backend enforces final eligibility.'}
            {powerId === 'restrict_day_candidates' && 'Choose exactly two living players for the next normal vote.'}
            {powerId === 'redirect' && 'Choose exactly two players: the first kill target is redirected to the second.'}
            {!['king_elimination', 'suicide_bomber', 'reveal_role', 'restrict_day_candidates', 'redirect'].includes(powerId) && 'Submit the selected role power. The backend enforces the detailed role-specific rules.'}
          </div>

          {requiredTargets > 0 && (
            <label className="action-label">
              <span>Target{requiredTargets > 1 ? `s (choose ${requiredTargets})` : ''}</span>
              <select
                multiple={requiredTargets > 1}
                disabled={submitted !== null}
                size={requiredTargets > 1 ? Math.min(6, Math.max(2, targets.length)) : undefined}
                value={selection.targetIds}
                onChange={(event: ChangeEvent<HTMLSelectElement>) => {
                  const values = Array.from(event.target.selectedOptions).map((option) => option.value)
                  chooseTargets(requiredTargets === 1 ? values.slice(0, 1) : values)
                }}
              >
                {targets.map((player) => <option key={player.player_id} value={player.player_id}>{player.display_name} · Seat {String(player.seat).padStart(2, '0')}{player.alive ? '' : ' · DEAD'}</option>)}
              </select>
            </label>
          )}

          {powerId === 'fake_role_reveal' && (
            <label className="action-label">
              <span>Fake role</span>
              <select disabled={submitted !== null} value={(selection.metadata.fake_role_id as string) ?? ''} onChange={(event) => setSelection((current) => ({ ...current, metadata: { ...current.metadata, fake_role_id: event.target.value } }))}>
                <option value="">Choose a role from this mode</option>
                {getRolesForMode(state.mode as GameMode).map((role) => <option key={role.id} value={role.id}>{role.label}</option>)}
              </select>
            </label>
          )}

          {(powerId === 'steal_power' || powerId === 'control_power') && selection.targetIds.length === 1 && (
            <>
              <label className="action-label">
                <span>Power to {powerId === 'steal_power' ? 'steal' : 'control'}</span>
                <select
                  value={(selection.metadata[powerId === 'steal_power' ? 'stolen_power_id' : 'controlled_power_id'] as string) ?? ''}
                  disabled={submitted !== null}
                  onChange={(event) => {
                    const key = powerId === 'steal_power' ? 'stolen_power_id' : 'controlled_power_id'
                    setSelection((current) => ({ ...current, metadata: { ...current.metadata, [key]: event.target.value } }))
                  }}
                >
                  <option value="">Choose an active night power</option>
                  {[...new Set(getRolesForMode(state.mode as GameMode).flatMap((role) => role.activePowers))]
                    .filter((id) => !NON_NIGHT_ACTIVE_POWERS.has(id))
                    .map((id) => <option key={id} value={id}>{formatPowerLabel(id)}</option>)}
                </select>
              </label>
              <BorrowedPowerTargetPicker
                state={state}
                selectedPower={borrowedPower ?? ''}
                metadata={selection.metadata}
                setMetadata={(metadata) => setSelection((current) => ({ ...current, metadata }))}
                disabled={submitted !== null}
              />
            </>
          )}

          <button className="primary-button full" disabled={actionBusy || submitted !== null || requiredTargets !== selection.targetIds.length} onClick={() => void submitAction()}>
            {actionBusy ? 'Submitting…' : submitted ? 'Submitted' : 'Submit Action'}
          </button>
        </>
      )}

      {submitted && <div className="action-success">Submitted: {submitted}. The God will resolve this phase.</div>}
      {actionMessage && <div className="action-success">{actionMessage}</div>}
      {actionError && <div className="error-box">{actionError}</div>}
    </div>
  )
}

function HistoryPanel({
  roomCode,
  token,
  tokenKind,
  refreshSignal = 0,
}: {
  roomCode: string | null
  token: string | null
  tokenKind: 'GOD' | 'PLAYER'
  refreshSignal?: number
}) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [history, setHistory] = useState<import('./types/game').GameHistory | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function load() {
    if (!roomCode || !token) return
    setBusy(true)
    setError(null)
    try {
      const result = await getGameHistory(roomCode, token, tokenKind)
      setHistory(result)
      setOpen(true)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to load game history.')
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (open && refreshSignal > 0) void load()
  }, [refreshSignal])

  return (
    <div className="history-panel">
      <button className="secondary-button full" disabled={busy} onClick={() => void load()}>
        {busy ? 'Loading History…' : open ? 'Refresh Game History' : 'Game History'}
      </button>
      {error && <div className="error-box">{error}</div>}
      {open && history && (
        <div className="history-list">
          {history.rounds.length === 0 && <div className="control-placeholder">No recorded eliminations, votes, or messages yet.</div>}
          {history.rounds.map((round) => (
            <div className="history-round" key={round.round_number}>
              <strong>Round {round.round_number}</strong>
              <span>{round.players_eliminated} eliminated</span>
              {round.votes.length > 0 && (
                <div className="history-detail">
                  <b>Votes</b>
                  {round.votes.map((vote, index) => <div key={`${vote.voter_id}-${index}`}>{vote.voter_name} → {vote.target_name} · {vote.stage.replace('_', ' ')}</div>)}
                </div>
              )}
              {round.events.length > 0 && (
                <div className="history-detail">
                  <b>Eliminations & Kills</b>
                  {round.events.map((event, index) => (
                    <div key={`${event.event_type}-${event.target_id}-${index}`}>
                      {event.phase} · {event.target_name} · {event.event_type === 'PLAYER_ELIMINATED' ? 'ELIMINATED BY VOTE' : 'KILLED'}
                    </div>
                  ))}
                </div>
              )}
              {round.messages.length > 0 && (
                <div className="history-detail">
                  <b>Messages</b>
                  {round.messages.map((message, index) => <div key={`${message.actor_id ?? 'system'}-${index}`}>{message.message}</div>)}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function PersonalHistoryPanel({
  me,
  players,
}: {
  me: PlayerGameState['me']
  players: PlayerGameState['players']
}) {
  const [open, setOpen] = useState(false)
  const targetNames = useMemo(() => new Map(players.map((player) => [player.player_id, player.display_name])), [players])
  const history = me.action_history ?? []

  function label(entry: PersonalActionHistoryEntry) {
    if (entry.confirmed_kill_target_ids.length > 0) return 'KILLED'
    if (entry.action_kind === 'DAY_VOTE') return 'VOTED'
    if (entry.power_id) return entry.power_id.replaceAll('_', ' ').toUpperCase()
    return entry.action_kind.replaceAll('_', ' ')
  }

  function names(ids: string[]) {
    return ids.map((id) => targetNames.get(id) ?? id).join(', ')
  }

  return (
    <div className="history-panel">
      <button className="secondary-button full" onClick={() => setOpen((value) => !value)}>
        {open ? 'Hide My History' : 'My Personal History'}
      </button>
      {open && (
        <div className="history-list">
          {history.length === 0 && <div className="control-placeholder">No personal actions recorded yet.</div>}
          {[...history].reverse().map((entry, index) => {
            const inherited = entry.actor_id !== me.player_id
            const targets = entry.confirmed_kill_target_ids.length > 0
              ? entry.confirmed_kill_target_ids
              : entry.successful_targets.length > 0
                ? entry.successful_targets
                : entry.target_ids
            return (
              <div className="history-round" key={`${entry.round_number}-${entry.actor_id}-${entry.action_kind}-${index}`}>
                <strong>Round {entry.round_number} · {entry.phase}</strong>
                <span>{label(entry)}{inherited ? ` · INHERITED FROM ${entry.actor_display_name}` : ''}</span>
                {targets.length > 0 && <div className="history-detail"><b>Target</b><div>{names(targets)}</div></div>}
                <div className="history-detail"><b>Outcome</b><div>{entry.outcome.replaceAll('_', ' ')}</div></div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

function PlayerGameScreen({
  state,
  roomCode,
  error,
  onBack,
  historyRefreshSignal,
}: {
  state: PlayerGameState
  roomCode: string | null
  error: string | null
  onBack: () => void
  historyRefreshSignal: number
}) {
  const [statement, setStatement] = useState('')
  const [statementResult, setStatementResult] = useState<string | null>(null)
  const [statementError, setStatementError] = useState<string | null>(null)
  const [statementBusy, setStatementBusy] = useState(false)
  const reconnectToken = roomCode ? localStorage.getItem(`mafiamadness:player:${roomCode}`) : null
  const me = state.me

  async function sendStatement() {
    if (!roomCode || !reconnectToken || !statement.trim()) return
    setStatementBusy(true)
    setStatementError(null)
    try {
      const result = await submitStatement(roomCode, reconnectToken, statement.trim())
      setStatementResult(result.message ?? 'Statement recorded.')
      setStatement('')
    } catch (caught) {
      setStatementResult(null)
      setStatementError(caught instanceof Error ? caught.message : 'Unable to submit statement.')
    } finally {
      setStatementBusy(false)
    }
  }

  return (
    <div className="lobby-screen">
      <button className="back-button" onClick={onBack}>← Leave game</button>
      <LobbyHeader label="LIVE GAME" roomCode={roomCode} phase={state.phase} />
      <div className="lobby-grid">
        <section className="lobby-card roster-card">
          <div className="card-heading"><span>PLAYERS</span><strong>{state.player_count} / {state.max_players}</strong></div>
          <PlayerRosterSections
            activePlayers={state.players.filter((player) => player.alive && player.in_game)}
            inactivePlayers={state.inactive_players ?? []}
            privateView={false}
          />
        </section>
        <aside className="lobby-card control-card">
          <PhaseCard state={state} role={me.current_role} />
          {(() => {
            const statuses = me.statuses
            const notifications = statuses && !Array.isArray(statuses) && typeof statuses === 'object' && Array.isArray(statuses.private_notifications)
              ? statuses.private_notifications.filter((value): value is JsonObject => Boolean(value && typeof value === 'object' && !Array.isArray(value)))
              : []
            const currentRoundNotifications = notifications.filter((notification) =>
              Number(notification.round_number) === state.round_number
            )
            return currentRoundNotifications.length > 0 ? (
              <div className="announcement-card">
                <strong>PRIVATE NOTIFICATIONS</strong>
                {currentRoundNotifications.map((notification, index) => (
                  typeof notification.message === 'string'
                    ? <p key={`${String(notification.type ?? 'notification')}-${String(notification.round_number)}-${index}`}>{notification.message}</p>
                    : null
                ))}
              </div>
            ) : null
          })()}

          {state.phase === 'DAY' && me.alive && me.in_game && !state.day_result_pending && (
            <>
              <DayVotePlayerPanel state={state} roomCode={roomCode} />
              <div className="statement-panel">
                <div className="action-heading"><span>DAY STATEMENT</span><strong>PUBLIC</strong></div>
                <textarea value={statement} onChange={(event) => setStatement(event.target.value)} maxLength={4000} placeholder="Speak to the village…" />
                <button className="secondary-button full" disabled={statementBusy || !statement.trim()} onClick={() => void sendStatement()}>
                  {statementBusy ? 'Sending…' : 'Submit Statement'}
                </button>
                {statementResult && <div className="action-success">{statementResult}</div>}
                {statementError && <div className="error-box">{statementError}</div>}
              </div>
            </>
          )}
          {state.phase === 'DAY' && state.day_result_pending && <div className="announcement-card"><strong>DAY RESULT</strong><p>The daytime elimination has been announced. Waiting for the God to start the night.</p></div>}
          {state.phase === 'DAY' && (!me.alive || !me.in_game) && !state.day_result_pending && <div className="control-placeholder">You cannot vote or use powers because you are no longer active.</div>}

          <GrannySacrificeVotePanel state={state} roomCode={roomCode} />
          <GroupMafiaVotePanel state={state} roomCode={roomCode} />
          <PlayerActionPanel state={state} roomCode={roomCode} />

          {state.phase === 'NIGHT' && (!me.alive || !me.in_game) && (
            <div className="control-placeholder">You cannot submit a night action because you are no longer alive/in the game.</div>
          )}
          {state.phase === 'MORNING' && <div className="announcement-card"><strong>Morning</strong><p>{state.morning_announcement?.message ? String(state.morning_announcement.message) : 'The God is preparing the morning announcement.'}</p></div>}
          {state.phase === 'VICTORY_CHECK' && <div className="control-placeholder">Victory conditions are being checked.</div>}
          {state.phase === 'GAME_OVER' && <div className="control-placeholder">The game is over.</div>}
          {state.phase === 'PAUSED' && <div className="control-placeholder">The game is paused by the God.</div>}
          <PersonalHistoryPanel me={me} players={state.players} />
          <HistoryPanel roomCode={roomCode} token={reconnectToken} tokenKind="PLAYER" refreshSignal={historyRefreshSignal} />
          {error && <div className="error-box">{error}</div>}
        </aside>
      </div>
    </div>
  )
}



function LateJoinerGodPanel({
  state, spectators, assignments, committedUniqueRoleIds, selectedRoles, onSelectedRolesChange, useHistory, onUseHistoryChange, roomCode, godToken, busy, onError, onBusy,
}: {
  state: GodGameState
  spectators: Array<GodGameState['players'][number]>
  assignments: Record<string, string>
  committedUniqueRoleIds: Set<string>
  selectedRoles: Record<string, string>
  onSelectedRolesChange: (value: Record<string, string>) => void
  useHistory: Record<string, boolean>
  onUseHistoryChange: (value: Record<string, boolean>) => void
  roomCode: string | null
  godToken: string | null
  busy: boolean
  onError: (value: string | null) => void
  onBusy: (value: boolean) => void
}) {
  const roleOptions = getRolesForMode(state.mode)

  function consumedUniqueIdsFor(rowPlayerId: string) {
    const consumed = new Set(committedUniqueRoleIds)
    const addUnique = (roleId: string) => {
      if (roleId && roleOptions.some((role) => role.id === roleId && role.unique)) consumed.add(roleId)
    }
    for (const roleId of Object.values(assignments)) addUnique(roleId)
    for (const [spectatorId, roleId] of Object.entries(selectedRoles)) {
      if (spectatorId === rowPlayerId) continue
      addUnique(roleId)
    }
    return consumed
  }

  function isRoleAvailable(rowPlayerId: string, roleId: string) {
    if (!roleId) return false
    const role = roleOptions.find((candidate) => candidate.id === roleId)
    if (!role) return false
    return !role.unique || !consumedUniqueIdsFor(rowPlayerId).has(role.id)
  }

  async function assign(playerId: string) {
    const roleId = selectedRoles[playerId]
    if (!roomCode || !godToken || !roleId) return

    if (!isRoleAvailable(playerId, roleId)) {
      onError('That role is no longer available. Refreshing the game state.')
      return
    }

    onError(null)
    onBusy(true)
    try {
      await assignLateRole(roomCode, godToken, playerId, roleId, Boolean(useHistory[playerId]))
      onSelectedRolesChange({ ...selectedRoles, [playerId]: '' })
      onUseHistoryChange({ ...useHistory, [playerId]: false })
    } catch (caught) {
      onError(caught instanceof Error ? caught.message : 'Unable to assign the late role.')
    } finally {
      onBusy(false)
    }
  }

  return (
    <div className="late-joiner-panel">
      <div className="action-heading">
        <span>LATE JOINERS</span>
        <strong>{spectators.length} WAITING</strong>
      </div>
      <div className="control-placeholder">
        Players who joined after the game started are spectators. Only currently
        unconsumed unique roles are offered here; repeatable roles remain available.
      </div>
      {spectators.map((player) => {
        const consumedForRow = consumedUniqueIdsFor(player.player_id)
        const availableForRow = roleOptions.filter((role) => !role.unique || !consumedForRow.has(role.id))
        return (
          <div className="late-joiner-row" key={player.player_id}>
            <div>
              <strong>{player.display_name}</strong>
              <span>Seat {String(player.seat).padStart(2, '0')} · SPECTATOR</span>
            </div>
            <select
              value={selectedRoles[player.player_id] ?? ''}
              onChange={(event) => onSelectedRolesChange({
                ...selectedRoles,
                [player.player_id]: event.target.value,
              })}
            >
              <option value="">Choose role</option>
              {(['VILLAGER', 'MAFIA', 'MAFIA_OUTSIDER', 'NEUTRAL'] as const).map((category) => {
                const categoryRoles = availableForRow.filter((role) => role.category === category)
                if (!categoryRoles.length) return null
                return (
                  <optgroup key={category} label={category.replace('_', ' ')}>
                    {categoryRoles.map((role) => (
                      <option key={role.id} value={role.id}>
                        {role.label}{role.unique ? ' · UNIQUE' : ' · MULTIPLE'}
                      </option>
                    ))}
                  </optgroup>
                )
              })}
            </select>
            {state.replacement_available && (
              <label className="vote-checkbox-row late-history-toggle">
                <input
                  type="checkbox"
                  checked={Boolean(useHistory[player.player_id])}
                  disabled={busy}
                  onChange={(event) => onUseHistoryChange({
                    ...useHistory,
                    [player.player_id]: event.target.checked,
                  })}
                />
                <span>Inherit the most recently removed player's history</span>
              </label>
            )}
            <button
              className="secondary-button"
              disabled={busy || !selectedRoles[player.player_id]}
              onClick={() => void assign(player.player_id)}
            >
              {busy ? 'Assigning…' : 'Make Player'}
            </button>
          </div>
        )
      })}
    </div>
  )
}

function SpectatorScreen({ state, roomCode, onBack, error }: { state: SpectatorGameState; roomCode: string | null; onBack: () => void; error: string | null }) {
  return (
    <div className="lobby-screen">
      <button className="back-button" onClick={onBack}>← Return home</button>
      <LobbyHeader label="SPECTATOR · WAITING ROOM" roomCode={roomCode} />
      <div className="lobby-grid">
        <section className="lobby-card roster-card">
          <div className="card-heading"><span>PLAYERS</span><strong>{state.active_players.length}</strong></div>
          <PlayerRosterSections
            activePlayers={state.active_players}
            inactivePlayers={state.inactive_players ?? []}
            privateView={false}
          />
        </section>
        <aside className="lobby-card control-card">
          <div className="card-heading"><span>YOUR STATUS</span><strong>SPECTATOR</strong></div>
          <div className="waiting-mark"><i /> Waiting for the God</div>
          <div className="identity-block">
            <strong>You joined the game.</strong>
            <span>Your account is connected as a spectator because the game had already started.</span>
          </div>
          <div className="stat-line"><span>Spectators</span><strong>{state.spectators.length}</strong></div>
          <div className="control-placeholder">The God can assign you a role at any time. When promoted, this screen will automatically change to your private player dashboard.</div>
          {state.morning_announcement?.message && <div className="announcement-card"><strong>Latest announcement</strong><p>{String(state.morning_announcement.message)}</p></div>}
          {error && <div className="error-box">{error}</div>}
        </aside>
      </div>
    </div>
  )
}


function DayVotePlayerPanel({ state, roomCode }: { state: PlayerGameState; roomCode: string | null }) {
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [submitted, setSubmitted] = useState(false)
  const [voteError, setVoteError] = useState<string | null>(null)
  const [voteBusy, setVoteBusy] = useState(false)

  const stage = state.day_vote.active_stage
  const candidateIds = stage === 'TOP_GROUP'
    ? state.day_vote.legal_candidate_ids
    : stage === 'FINAL'
      ? state.day_vote.final_candidate_ids
      : stage === 'TIE_BREAK'
        ? state.day_vote.tie_break_candidate_ids
        : []

  const candidates = state.players.filter((player) =>
    candidateIds.includes(player.player_id) && player.alive && player.in_game
  )
  const reconnectToken = roomCode ? localStorage.getItem(`mafiamadness:player:${roomCode}`) : null

  useEffect(() => {
    const ownLiveVote = state.day_vote.live_votes?.find((vote) => vote.voter_id === state.me.player_id)
    setSelectedIds(ownLiveVote?.target_ids ?? [])
    setSubmitted(Boolean(ownLiveVote))
    setVoteError(null)
  }, [stage, state.round_number, state.day_vote.live_votes, state.me.player_id])

  function toggleTarget(playerId: string) {
    setSelectedIds((current) =>
      current.includes(playerId)
        ? current.filter((id) => id !== playerId)
        : [...current, playerId],
    )
    setSubmitted(false)
  }

  async function castVote() {
    if (!roomCode || !reconnectToken || !stage || selectedIds.length === 0) return
    setVoteError(null)
    setVoteBusy(true)
    try {
      await submitDayVote(roomCode, reconnectToken, stage, selectedIds)
      setSubmitted(true)
    } catch (caught) {
      setVoteError(caught instanceof Error ? caught.message : 'Unable to submit votes.')
    } finally {
      setVoteBusy(false)
    }
  }

  if (state.day_interruption.pending) {
    return <div className="day-vote-panel">
      <div className="action-heading">
        <span>DAY VOTE</span>
        <strong>INTERRUPTED</strong>
      </div>
      <div className="control-placeholder">A King or Suicide Bomber interruption is pending. The God must decide before the day vote can continue or be cancelled.</div>
      {state.day_interruption.requests.length > 0 && (
        <div className="vote-result">
          <div className="vote-result-title">PENDING INTERRUPTION</div>
          {state.day_interruption.requests.map((request) => {
            const actor = state.players.find((player) => player.player_id === request.actor_id)?.display_name ?? request.actor_id
            const target = state.players.find((player) => player.player_id === request.target_id)?.display_name ?? request.target_id
            return <div className="vote-candidate" key={request.request_id}>{formatPowerLabel(request.kind)} · {actor} → {target}</div>
          })}
        </div>
      )}
    </div>
  }

  if (!stage) {
    return <div className="control-placeholder">Day voting has not started yet. Wait for the God to open the vote.</div>
  }

  return (
    <div className="day-vote-panel">
      <div className="action-heading">
        <span>DAY VOTE</span>
        <strong>{stage.replace('_', ' ')}</strong>
      </div>
      <div className="action-description">Select everyone you want to vote for, including yourself. You can change your selections before the stage is resolved.</div>
      <div className="vote-checkbox-list">
        {candidates.map((player) => (
          <label className="vote-checkbox-row" key={player.player_id}>
            <input
              type="checkbox"
              checked={selectedIds.includes(player.player_id)}
              onChange={() => toggleTarget(player.player_id)}
              disabled={voteBusy}
            />
            <span>{player.display_name}</span>
            {player.player_id === state.me.player_id && <em>YOU</em>}
          </label>
        ))}
      </div>
      <button className="primary-button full" disabled={voteBusy || selectedIds.length === 0} onClick={() => void castVote()}>
        {voteBusy ? 'Submitting…' : submitted ? 'Change Votes' : 'Submit Votes'}
      </button>
      {submitted && <div className="action-success">Your votes are live and visible to everyone.</div>}
      {voteError && <div className="error-box">{voteError}</div>}
      <LiveVotePanel liveVotes={state.day_vote.live_votes ?? []} players={state.players} />
    </div>
  )
}

function PlayerLobby({ state, roomCode, error, onBack }: { state: PlayerGameState | null; roomCode: string | null; error: string | null; onBack: () => void }) {
  return (
    <div className="lobby-screen">
      <button className="back-button" onClick={onBack}>← Return home</button>
      <LobbyHeader label="PLAYER LOBBY" roomCode={roomCode} phase={state?.phase} />
      <div className="lobby-grid">
        <section className="lobby-card roster-card">
          <div className="card-heading"><span>PLAYERS</span><strong>{state?.player_count ?? 0} / {state?.max_players ?? '—'}</strong></div>
          <PlayerRosterSections
            activePlayers={state?.players.filter((player) => player.alive && player.in_game) ?? []}
            inactivePlayers={state?.inactive_players ?? []}
            privateView={false}
          />
        </section>
        <aside className="lobby-card control-card">
          <div className="card-heading"><span>YOUR STATUS</span></div>
          <div className="stat-line"><span>Name</span><strong>{state?.me.display_name ?? 'LOADING'}</strong></div>
          <div className="stat-line"><span>Seat</span><strong>{state?.me.seat ?? '—'}</strong></div>
          <div className="stat-line"><span>Role</span><strong>{state?.me.current_role ?? 'HIDDEN'}</strong></div>
          <div className="control-placeholder">Wait for the God to finish role assignment. Your private game state will update automatically.</div>
          {error && <div className="error-box">{error}</div>}
        </aside>
      </div>
    </div>
  )
}
