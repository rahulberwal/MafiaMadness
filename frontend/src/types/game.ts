export type GameMode = 'normal' | 'extended' | 'turbo'
export type GamePhase =
  | 'LOBBY'
  | 'ROLE_ASSIGNMENT'
  | 'DAY'
  | 'NIGHT'
  | 'MORNING'
  | 'VICTORY_CHECK'
  | 'PAUSED'
  | 'GAME_OVER'
  | 'CANCELLED'

export type GameStatus = GamePhase
export type VoteStage = 'TOP_GROUP' | 'FINAL' | 'TIE_BREAK'
export type ParticipantType = 'PLAYER' | 'DEMIGOD' | 'SPECTATOR' | 'BANNED'
export type ActiveParticipantType = Exclude<ParticipantType, 'SPECTATOR'>

export type ResolutionOutcome = 'SUCCESS' | 'NO_EFFECT' | 'BLOCKED' | 'INVALID'

export type ActionKind =
  | 'NIGHT_POWER'
  | 'DAY_POWER'
  | 'GROUP_MAFIA_KILL'
  | 'DAY_VOTE'
  | 'KING_ELIMINATION'
  | 'SUICIDE_BOMBER'

export type JsonPrimitive = string | number | boolean | null
export type JsonObject = { [key: string]: JsonValue }
export type JsonValue = JsonPrimitive | JsonObject | JsonValue[]

export interface DayVoteState {
  round_number: number | null
  active_stage: VoteStage | null
  legal_candidate_ids: string[]
  top_group_ids: string[]
  final_candidate_ids: string[]
  tie_break_candidate_ids: string[]
  survivor_replacement_used: boolean
  live_votes: Array<{ voter_id: string; target_ids: string[] }>
}

export interface CreateGameResponse {
  id: string
  room_code: string
  status: GameStatus
  mode: GameMode
  ruleset_version: string
  role_config_version: string
  mode_version: string
  max_players: number
  god_token: string
}

export interface JoinGameResponse {
  participant_type: ParticipantType | 'SPECTATOR'
  game_id: string
  room_code: string
  player_id: string
  session_id: string
  display_name: string
  seat: number
  status: GameStatus
  reconnect_token: string
}

export interface PublicPlayerState {
  player_id: string
  display_name: string
  seat: number
  alive: boolean
  in_game: boolean
}

export interface PersonalActionHistoryEntry {
  round_number: number
  phase: string
  actor_id: string
  actor_display_name: string
  action_kind: ActionKind
  power_id: string | null
  target_ids: string[]
  successful_targets: string[]
  blocked_targets: string[]
  outcome: ResolutionOutcome
  message: string | null
  confirmed_kill_target_ids: string[]
  metadata: JsonObject
  effects: JsonValue[]
}

export interface PrivatePlayerState extends PublicPlayerState {
  participant_type: ParticipantType
  original_role: string | null
  current_role: string | null
  original_alignment: string | null
  current_alignment: string | null
  team: string | null
  statuses: JsonValue[] | JsonObject | null
  powers: JsonObject | null
  role_history: JsonValue[] | null
  action_history: PersonalActionHistoryEntry[] | null
  death_info: JsonObject | null
  connection_state: string
  known_group_mafia_ids: string[]
}

export interface DayInterruptionRequest {
  request_id: string
  actor_id: string
  kind: string
  target_id: string
  accepted_at: number
}

export interface DayInterruptionState {
  pending: boolean
  resolved: boolean
  requests: DayInterruptionRequest[]
}

export interface SpectatorGameState {
  game_id: string
  room_code: string
  participant_type: 'SPECTATOR'
  spectators: PublicPlayerState[]
  active_players: PublicPlayerState[]
  inactive_players: PublicPlayerState[]
  morning_announcement: JsonObject | null
  day_interruption: DayInterruptionState
  night_resolved: boolean
  day_result_pending: boolean
}

export interface PlayerGameState {
  participant_type: ParticipantType
  game_id: string
  room_code: string
  status: GameStatus
  round_number: number
  phase: GamePhase
  mode: GameMode
  ruleset_version: string
  role_config_version: string
  mode_version: string
  max_players: number
  player_count: number
  players: PublicPlayerState[]
  inactive_players: PublicPlayerState[]
  me: PrivatePlayerState
  day_vote: DayVoteState
  morning_announcement: JsonObject | null
  day_interruption: DayInterruptionState
  night_resolved: boolean
  day_result_pending: boolean
}

export interface GodGameState {
  game_id: string
  room_code: string
  status: GameStatus
  round_number: number
  phase: GamePhase
  mode: GameMode
  ruleset_version: string
  role_config_version: string
  mode_version: string
  max_players: number
  starting_core_players: number | null
  god_player_id: string | null
  player_count: number
  players: PrivatePlayerState[]
  replacement_available: boolean
  inactive_players: PublicPlayerState[]
  day_vote: DayVoteState
  morning_announcement: JsonObject | null
  day_interruption: DayInterruptionState
  night_resolved: boolean
  day_result_pending: boolean
  night_resolution_log: JsonObject[]
}

export type LivePlayerState = PlayerGameState | SpectatorGameState

export interface PublicGameEvent {
  event_id: string
  game_id: string
  event_type: string
  round_number: number
  phase: string
  actor_id: string | null
  target_id: string | null
  data: JsonObject
}

export interface RoleAssignment {
  player_id: string
  role_id: string
}

export interface GodTransitionResponse {
  game_id: string
  room_code: string
  status: GameStatus
  phase: GamePhase
  round_number: number
}

export interface GodSetupRolesResponse extends GodTransitionResponse {
  starting_core_players: number
  assignment_count: number
}

export interface GodParticipantUpdateResponse {
  game_id: string
  room_code: string
  player_id: string
  participant_type: 'SPECTATOR' | 'DEMIGOD'
}

export interface GodLateRoleAssignmentResponse {
  game_id: string
  room_code: string
  player_id: string
  role_id: string
  participant_type: 'PLAYER'
  phase: GamePhase
}

export interface GameHistoryVote {
  stage: VoteStage
  voter_id: string
  voter_name: string
  target_id: string
  target_name: string
}

export interface GameHistoryMessage {
  message: string
  actor_id: string | null
  target_id: string | null
}

export interface GameHistoryEvent {
  event_type: string
  phase: string
  target_id: string
  target_name: string
  reason: string | null
}

export interface GameHistoryRound {
  round_number: number
  votes: GameHistoryVote[]
  players_eliminated: number
  villagers_eliminated: number | null
  mafia_eliminated: number | null
  neutral_eliminated: number | null
  messages: GameHistoryMessage[]
  events: GameHistoryEvent[]
}

export interface GameHistory {
  rounds: GameHistoryRound[]
}
