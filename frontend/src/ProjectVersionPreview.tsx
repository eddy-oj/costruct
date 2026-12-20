import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, type ProjectVersionSummary } from './api'
import { CanvasSurface } from './canvas/CanvasSurface'
import { cameraZoomAtViewportCenter } from './canvas/cameraTransform'
import { cameraForBoardContents } from './canvas/fitCamera'
import { boardFromSnapshot, createCanvasStore } from './canvas/engine/store'

interface Props {
  projectId: string
  boardId: string
  version: ProjectVersionSummary
  onClose: () => void
}

export function ProjectVersionPreview({ projectId, boardId, version, onClose }: Props) {
  const bodyRef = useRef<HTMLDivElement>(null)
  const [, setCameraRevision] = useState(0)
  const snapshotQuery = useQuery({
    queryKey: ['project-version-snapshot', projectId, version.id, boardId],
    queryFn: () => api.projectVersionSnapshot(projectId, version.id, boardId),
  })
  const store = useMemo(() => snapshotQuery.data
    ? createCanvasStore(boardFromSnapshot(snapshotQuery.data), snapshotQuery.data)
    : null, [snapshotQuery.data])

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [onClose])

  const zoomBy = (factor: number) => {
    if (!store) return
    const current = store.$camera.get()
    store.actions.setCamera(cameraZoomAtViewportCenter(current, current.zoom * factor))
    setCameraRevision((revision) => revision + 1)
  }

  const fitView = () => {
    if (!store || !snapshotQuery.data || !bodyRef.current) return
    const bounds = bodyRef.current.getBoundingClientRect()
    store.actions.setCamera(cameraForBoardContents(
      Object.values(store.doc.board.nodes),
      snapshotQuery.data,
      { width: bounds.width, height: bounds.height },
      store.$camera.get(),
      store.$floorSpacing.get(),
    ))
    setCameraRevision((revision) => revision + 1)
  }

  return <section className="project-version-preview" aria-label={`Viewing version ${version.sequence}: ${version.label}`}>
    <header>
      <button className="project-version-preview__back" type="button" onClick={onClose}>← Back to version details</button>
      <div><span>Saved canvas · Read only</span><strong>V{version.sequence} · {version.label}</strong><small>Saved by {version.created_by.display_name} · {new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(version.created_at))}</small></div>
    </header>
    <div ref={bodyRef} className="project-version-preview__body">
      {snapshotQuery.isLoading && <div className="project-version-preview__state">Loading saved canvas…</div>}
      {snapshotQuery.isError && <div className="project-version-preview__state project-version-preview__state--error">
        <strong>That saved canvas could not be opened.</strong>
        <span>{(snapshotQuery.error as Error).message}</span>
        <button type="button" onClick={() => void snapshotQuery.refetch()}>Retry</button>
      </div>}
      {store && snapshotQuery.data && <div className="project-version-preview__canvas" aria-label="Saved canvas preview">
        <CanvasSurface
          store={store}
          snapshot={snapshotQuery.data}
          onScheduleMove={() => undefined}
          onDeleteTimelineTask={() => undefined}
          onDependencyPick={() => undefined}
          onTimelineTaskStatusChange={() => undefined}
          onTimelineTaskTypeChange={() => undefined}
          onManageTimelineTaskDependencies={() => undefined}
          onAssignTimelineTask={() => undefined}
          onAssignmentDrop={() => undefined}
        />
      </div>}
      {store && <div className="project-version-preview__controls" role="toolbar" aria-label="Saved canvas view controls">
        <button type="button" aria-label="Zoom out saved canvas" onClick={() => zoomBy(.8)}>−</button>
        <button type="button" onClick={fitView}>Fit canvas</button>
        <button type="button" aria-label="Zoom in saved canvas" onClick={() => zoomBy(1.25)}>+</button>
        <span>View controls only — this version cannot be edited.</span>
      </div>}
    </div>
  </section>
}
