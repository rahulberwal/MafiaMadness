import { io, type Socket } from 'socket.io-client'

export function connectGameSocket(auth: { reconnect_token: string } | { god_token: string }): Socket {
  return io(window.location.origin, {
    path: '/socket.io',
    transports: ['websocket', 'polling'],
    upgrade: true,
    auth,
    reconnection: true,
    reconnectionAttempts: Infinity,
  })
}
