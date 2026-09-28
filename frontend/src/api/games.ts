import type {
  CreateGameResponse,
  GameMode,
  GodGameState,
  GodSetupRolesResponse,
  JoinGameResponse,
  JsonObject,
  PlayerGameState,
  SpectatorGameState,
  GodTransitionResponse,
  GodParticipantUpdateResponse,
  GodLateRoleAssignmentResponse,
  RoleAssignment,
  VoteStage,
  ActionKind,
  GamePhase,
  ResolutionOutcome,
} from '../types/game'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
    ...init,
  })

  if (!response.ok) {
    let message = `Request failed (${response.status})`
    try {
      const body = (await response.json()) as { detail?: unknown }
      if (Array.isArray(body.detail)) {
        message = body.detail
          .map((item) => {
            if (typeof item === 'string') return item
            if (item && typeof item === 'object' && 'msg' in item) return String(item.msg)
            return ''
          })
          .filter(Boolean)
          .join('; ')
          || message
      } else if (typeof body.detail === 'string') {
        message = body.detail
      }
    } catch {
      // Keep the HTTP status as the fallback error message.
    }
    throw new Error(message)
  }

  return response.json() as Promise<T>
}

export function createGame(mode: GameMode) {
  return request<CreateGameResponse>('/games', {
    method: 'POST',
    body: JSON.stringify({ mode }),
  })
}

export function joinGame(roomCode: string, displayName: string) {
  return request<JoinGameResponse>(`/games/${encodeURIComponent(roomCode)}/join`, {
    method: 'POST',
    body: JSON.stringify({ display_name: displayName }),
  })
}

export function getPlayerGameState(roomCode: string, reconnectToken: string) {
  return request<PlayerGameState | SpectatorGameState>(
    `/games/${encodeURIComponent(roomCode)}/state?reconnect_token=${encodeURIComponent(reconnectToken)}`,
  )
}

export function getGodGameState(roomCode: string, godToken: string) {
  return request<GodGameState>(
    `/games/${encodeURIComponent(roomCode)}/god/state?god_token=${encodeURIComponent(godToken)}`,
  )
}

export interface GodRemovePlayerResponse {
  game_id: string
  room_code: string
  player_id: string
  display_name: string
  seat: number
  in_game: boolean
  alive: boolean
  left_at: string
}

export function godRemovePlayer(roomCode: string, godToken: string, playerId: string) {
  return request<GodRemovePlayerResponse>(`/games/${encodeURIComponent(roomCode)}/god/remove-player`, {
    method: 'POST',
    body: JSON.stringify({ god_token: godToken, player_id: playerId }),
  })
}

export interface PlayerActionResponse {
  game_id: string
  room_code: string
  round_number: number
  phase: GamePhase
  outcome: ResolutionOutcome
  actor_id: string
  action_kind: ActionKind
  power_id: string | null
  target_ids: string[]
  successful_targets: string[]
  blocked_targets: string[]
  message?: string | null
  action_id: string | null
}

export function submitPlayerAction(
  roomCode: string,
  reconnectToken: string,
  actionKind: ActionKind,
  powerId: string | null,
  targetIds: string[],
  metadata: JsonObject = {},
) {
  return request<PlayerActionResponse>(`/games/${encodeURIComponent(roomCode)}/action`, {
    method: 'POST',
    body: JSON.stringify({
      reconnect_token: reconnectToken,
      action_kind: actionKind,
      power_id: powerId,
      target_ids: targetIds,
      metadata,
    }),
  })
}

export interface SurvivorReplacementResponse {
  game_id: string
  room_code: string
  round_number: number
  survivor_id: string
  replacement_id: string
  original_candidate_ids: string[]
  final_candidate_ids: string[]
}

export function submitSurvivorReplacement(
  roomCode: string,
  reconnectToken: string,
  replacementId: string,
) {
  return request<SurvivorReplacementResponse>(`/games/${encodeURIComponent(roomCode)}/survivor-replacement`, {
    method: 'POST',
    body: JSON.stringify({
      reconnect_token: reconnectToken,
      replacement_id: replacementId,
    }),
  })
}

export function startRoleAssignment(roomCode: string, godToken: string) {
  return request<GodTransitionResponse>(
    `/games/${encodeURIComponent(roomCode)}/god/start-role-assignment`,
    {
      method: 'POST',
      body: JSON.stringify({ god_token: godToken }),
    },
  )
}


export function startNight(roomCode: string, godToken: string) {
  return request<GodTransitionResponse>(
    `/games/${encodeURIComponent(roomCode)}/god/start-night`,
    { method: 'POST', body: JSON.stringify({ god_token: godToken }) },
  )
}

export function resolveNight(roomCode: string, godToken: string) {
  return request<GodTransitionResponse & { processed_action_count: number; finalized_death_ids: string[]; resolution_log: JsonObject[] }>(
    `/games/${encodeURIComponent(roomCode)}/god/resolve-night`,
    { method: 'POST', body: JSON.stringify({ god_token: godToken }) },
  )
}

export function startMorning(roomCode: string, godToken: string) {
  return request<GodTransitionResponse>(
    `/games/${encodeURIComponent(roomCode)}/god/start-morning`,
    { method: 'POST', body: JSON.stringify({ god_token: godToken }) },
  )
}

export function startVictoryCheck(roomCode: string, godToken: string) {
  return request<GodTransitionResponse>(
    `/games/${encodeURIComponent(roomCode)}/god/start-victory-check`,
    { method: 'POST', body: JSON.stringify({ god_token: godToken }) },
  )
}

export function resolveVictoryCheck(roomCode: string, godToken: string) {
  return request<GodTransitionResponse & { outcome: string; living_mafia: number; living_villagers: number; living_core_players: number; check_activated: boolean; activation_threshold: number; mafia_ratio_met: boolean; all_mafia_eliminated: boolean }>(
    `/games/${encodeURIComponent(roomCode)}/god/resolve-victory-check`,
    { method: 'POST', body: JSON.stringify({ god_token: godToken }) },
  )
}

export function updateRoundZeroRoles(roomCode: string, godToken: string, assignments: RoleAssignment[]) {
  return request<GodSetupRolesResponse>(
    `/games/${encodeURIComponent(roomCode)}/god/update-round-zero-roles`,
    {
      method: 'POST',
      body: JSON.stringify({ god_token: godToken, assignments }),
    },
  )
}


export function setupRoles(roomCode: string, godToken: string, assignments: RoleAssignment[]) {
  return request<GodSetupRolesResponse>(
    `/games/${encodeURIComponent(roomCode)}/god/setup-roles`,
    {
      method: 'POST',
      body: JSON.stringify({ god_token: godToken, assignments }),
    },
  )
}


export interface DayVoteStartResponse {
  game_id: string
  room_code: string
  round_number: number
  stage: VoteStage
}

export interface DayVoteTopGroupResponse extends DayVoteStartResponse {
  legal_candidate_ids: string[]
  vote_counts: Record<string, number>
  top_group_ids: string[]
  complete: boolean
}

export interface DayVoteCompletionResponse {
  game_id: string
  room_code: string
  round_number: number
  stage: VoteStage
  elimination_ids: string[]
  status: string
  phase: string
}

export interface DayVoteResolutionResponse {
  game_id: string
  room_code: string
  round_number: number
  stage: VoteStage
  candidate_ids: string[]
  vote_counts: Record<string, number>
  tied_ids: string[]
  elimination_ids: string[]
  requires_tie_break?: boolean
  complete: boolean
}

export interface DayVoteSubmissionResponse {
  vote_id: string | null
  game_id: string
  room_code: string
  round_number: number
  stage: VoteStage
  voter_id: string
  target_id: string | null
  target_ids: string[]
  submitted_at: string
  updated: boolean
}

export function startDayVoteTopGroup(roomCode: string, godToken: string) {
  return request<DayVoteStartResponse>(`/games/${encodeURIComponent(roomCode)}/god/day-vote/start-top-group`, {
    method: 'POST',
    body: JSON.stringify({ god_token: godToken }),
  })
}

export function resolveDayVoteTopGroup(roomCode: string, godToken: string) {
  return request<DayVoteTopGroupResponse>(`/games/${encodeURIComponent(roomCode)}/god/day-vote/resolve-top-group`, {
    method: 'POST',
    body: JSON.stringify({ god_token: godToken }),
  })
}

export function startDayVoteFinal(roomCode: string, godToken: string) {
  return request<DayVoteStartResponse>(`/games/${encodeURIComponent(roomCode)}/god/day-vote/start-final`, {
    method: 'POST',
    body: JSON.stringify({ god_token: godToken }),
  })
}

export function resolveDayVoteFinal(roomCode: string, godToken: string) {
  return request<DayVoteResolutionResponse>(`/games/${encodeURIComponent(roomCode)}/god/day-vote/resolve-final`, {
    method: 'POST',
    body: JSON.stringify({ god_token: godToken }),
  })
}

export function resolveDayVoteTieBreak(roomCode: string, godToken: string) {
  return request<DayVoteResolutionResponse>(`/games/${encodeURIComponent(roomCode)}/god/day-vote/resolve-tie-break`, {
    method: 'POST',
    body: JSON.stringify({ god_token: godToken }),
  })
}

export function startDayVoteTieBreak(roomCode: string, godToken: string) {
  return request<DayVoteStartResponse>(`/games/${encodeURIComponent(roomCode)}/god/day-vote/start-tie-break`, {
    method: 'POST',
    body: JSON.stringify({ god_token: godToken }),
  })
}

export function completeDayVote(roomCode: string, godToken: string, stage: VoteStage) {
  return request<DayVoteCompletionResponse>(`/games/${encodeURIComponent(roomCode)}/god/day-vote/complete`, {
    method: 'POST',
    body: JSON.stringify({ god_token: godToken, stage }),
  })
}

export type MafiaVoteStage = 'PRIMARY' | 'TIE_BREAK'

export interface MafiaVoteState {
  round_number: number
  stage: MafiaVoteStage
  group_members: Array<{ player_id: string; display_name: string; seat: number; alive: boolean; in_game: boolean }>
  target_players: Array<{ player_id: string; display_name: string; seat: number; alive: boolean; in_game: boolean }>
  own_vote_target_id: string | null
  vote_counts: Record<string, number>
  tied_target_ids: string[]
}

export interface MafiaVoteResolutionResponse {
  round_number: number
  stage: MafiaVoteStage
  selected_target_id: string | null
  tied_target_ids: string[]
  requires_tie_break: boolean
  reason: string
}

export function getMafiaVoteState(roomCode: string, reconnectToken: string) {
  return request<MafiaVoteState>(`/games/${encodeURIComponent(roomCode)}/mafia-vote/state?reconnect_token=${encodeURIComponent(reconnectToken)}`)
}

export function submitMafiaVote(roomCode: string, reconnectToken: string, stage: MafiaVoteStage, targetId: string) {
  return request<MafiaVoteState>(`/games/${encodeURIComponent(roomCode)}/mafia-vote`, {
    method: 'POST',
    body: JSON.stringify({ reconnect_token: reconnectToken, stage, target_id: targetId }),
  })
}

export function resolveMafiaVote(roomCode: string, godToken: string) {
  return request<MafiaVoteResolutionResponse>(`/games/${encodeURIComponent(roomCode)}/god/mafia-vote/resolve`, {
    method: 'POST',
    body: JSON.stringify({ god_token: godToken }),
  })
}

export interface GrannySacrificeVoteState {
  round_number: number
  stage: 'PRIMARY' | 'TIE_BREAK'
  group_members: Array<{ player_id: string; display_name: string; seat: number; alive: boolean; in_game: boolean }>
  target_players: Array<{ player_id: string; display_name: string; seat: number; alive: boolean; in_game: boolean }>
  own_vote_target_id: string | null
  vote_counts: Record<string, number>
  tied_target_ids: string[]
  pending: boolean
  resolved: boolean
  selected_target_id: string | null
}

export interface GodGrannySacrificeResolutionResponse {
  round_number: number
  stage: 'PRIMARY' | 'TIE_BREAK'
  selected_target_id: string | null
  tied_target_ids: string[]
  requires_tie_break: boolean
  reason: string
}

export function getGrannySacrificeState(roomCode: string, reconnectToken: string) {
  return request<GrannySacrificeVoteState>(`/games/${encodeURIComponent(roomCode)}/granny-sacrifice/state?reconnect_token=${encodeURIComponent(reconnectToken)}`)
}

export function submitGrannySacrificeVote(roomCode: string, reconnectToken: string, stage: 'PRIMARY' | 'TIE_BREAK', targetId: string) {
  return request<GrannySacrificeVoteState>(`/games/${encodeURIComponent(roomCode)}/granny-sacrifice`, {
    method: 'POST',
    body: JSON.stringify({ reconnect_token: reconnectToken, stage, target_id: targetId }),
  })
}

export function getGodGrannySacrificeState(roomCode: string, godToken: string) {
  return request<GrannySacrificeVoteState>(`/games/${encodeURIComponent(roomCode)}/god/granny-sacrifice/state?god_token=${encodeURIComponent(godToken)}`)
}

export function resolveGrannySacrifice(roomCode: string, godToken: string) {
  return request<GodGrannySacrificeResolutionResponse>(`/games/${encodeURIComponent(roomCode)}/god/granny-sacrifice/resolve`, {
    method: 'POST',
    body: JSON.stringify({ god_token: godToken }),
  })
}

export function submitDayVote(
  roomCode: string,
  reconnectToken: string,
  stage: VoteStage,
  targetIds: string[],
) {
  return request<DayVoteSubmissionResponse>(`/games/${encodeURIComponent(roomCode)}/vote`, {
    method: 'POST',
    body: JSON.stringify({ reconnect_token: reconnectToken, stage, target_ids: targetIds }),
  })
}

export function pauseGame(roomCode:string, godToken:string){return request<GodTransitionResponse>(`/games/${encodeURIComponent(roomCode)}/god/pause`,{method:'POST',body:JSON.stringify({god_token:godToken})})}
export function resumeGame(roomCode:string, godToken:string){return request<GodTransitionResponse>(`/games/${encodeURIComponent(roomCode)}/god/resume`,{method:'POST',body:JSON.stringify({god_token:godToken})})}
export function endGame(roomCode:string, godToken:string){return request<GodTransitionResponse>(`/games/${encodeURIComponent(roomCode)}/god/end`,{method:'POST',body:JSON.stringify({god_token:godToken})})}
export function cancelGame(roomCode:string, godToken:string){return request<GodTransitionResponse>(`/games/${encodeURIComponent(roomCode)}/god/cancel`,{method:'POST',body:JSON.stringify({god_token:godToken})})}
export function resolveDayInterruption(roomCode:string,godToken:string,winningRequestId:string){return request<GodTransitionResponse & {outcome:string;winning_request_id:string|null;winning_actor_id:string|null;winning_target_id:string|null;requires_god_decision:boolean}>(`/games/${encodeURIComponent(roomCode)}/god/day-interruption/resolve`,{method:'POST',body:JSON.stringify({god_token:godToken,winning_request_id:winningRequestId})})}
export function getGameHistory(roomCode:string,token:string,tokenKind:'GOD'|'PLAYER'){
  const query = tokenKind === 'GOD' ? `god_token=${encodeURIComponent(token)}` : `reconnect_token=${encodeURIComponent(token)}`
  return request<import('../types/game').GameHistory>(`/games/${encodeURIComponent(roomCode)}/history?${query}`)
}
export function disconnectGame(roomCode:string,reconnectToken:string){return request<{connected:boolean}>(`/games/${encodeURIComponent(roomCode)}/disconnect`,{method:'POST',body:JSON.stringify({reconnect_token:reconnectToken})})}
export function reconnectGame(roomCode:string,reconnectToken:string){return request<{status:string}>(`/games/${encodeURIComponent(roomCode)}/reconnect`,{method:'POST',body:JSON.stringify({reconnect_token:reconnectToken})})}
export function leaveGame(roomCode:string,reconnectToken:string){return request<{in_game:boolean;alive:boolean}>(`/games/${encodeURIComponent(roomCode)}/leave`,{method:'POST',body:JSON.stringify({reconnect_token:reconnectToken})})}
export function updateParticipant(
  roomCode: string,
  godToken: string,
  playerId: string,
  participantType: 'SPECTATOR' | 'DEMIGOD',
) {
  return request<GodParticipantUpdateResponse>(
    `/games/${encodeURIComponent(roomCode)}/god/participant`,
    {
      method: 'POST',
      body: JSON.stringify({
        god_token: godToken,
        player_id: playerId,
        participant_type: participantType,
      }),
    },
  )
}

export function assignLateRole(
  roomCode: string,
  godToken: string,
  playerId: string,
  roleId: string,
  useLastRemovedHistory = false,
) {
  return request<GodLateRoleAssignmentResponse>(
    `/games/${encodeURIComponent(roomCode)}/god/assign-late-role`,
    {
      method: 'POST',
      body: JSON.stringify({
        god_token: godToken,
        player_id: playerId,
        role_id: roleId,
        use_last_removed_history: useLastRemovedHistory,
      }),
    },
  )
}
export interface StatementResponse {
  game_id: string
  room_code: string
  round_number: number
  player_id: string
  word_count: number
  forced_role_reveal: boolean
  revealed_role: string | null
  message: string
}

export function submitStatement(roomCode: string, reconnectToken: string, statement: string) {
  return request<StatementResponse>(`/games/${encodeURIComponent(roomCode)}/statement`, {
    method: 'POST',
    body: JSON.stringify({ reconnect_token: reconnectToken, statement }),
  })
}
