import type { ProjectPresenceUser } from './types'

interface ProjectPresenceProps {
  users: ProjectPresenceUser[]
  currentBoardId: string
  mcpActive: boolean
}

const initials = (name: string) => name.trim().split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase() || '?'

export function ProjectPresence({ users, currentBoardId, mcpActive }: ProjectPresenceProps) {
  const visible = users.slice(0, 4)
  return <div className="project-presence" aria-label={`${users.length} people live on this project`}>
    {mcpActive && <span className="project-presence__mcp" role="status"><i />MCP updated</span>}
    <div className="project-presence__avatars">
      {visible.map((user) => {
        const boardNames = user.boards.map((board) => `${board.name}${board.id === currentBoardId ? ' (this board)' : ''}`)
        return <span className={`project-presence__person is-${user.status}`} key={user.userId} tabIndex={0} aria-label={`${user.displayName}, ${user.status}`}>
          <b>{initials(user.displayName)}</b>
          <span className="project-presence__detail" role="tooltip"><strong>{user.displayName}</strong><small>{user.status === 'active' ? 'Active now' : 'Idle'}{user.connectionCount > 1 ? ` · ${user.connectionCount} tabs` : ''}</small><em>{boardNames.length ? boardNames.join(', ') : 'Project open'}</em></span>
        </span>
      })}
      {users.length > visible.length && <span className="project-presence__more">+{users.length - visible.length}</span>}
    </div>
  </div>
}
