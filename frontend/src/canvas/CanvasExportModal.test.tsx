import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardDocument, BoardSnapshot } from '../types'

const exportMocks = vi.hoisted(() => ({
  serverExport: vi.fn(async () => new Blob(['processed'], { type: 'image/png' })),
  pdf: vi.fn(async () => new Blob(['%PDF-1.7'], { type:'application/pdf' })),
  svg: vi.fn(async () => new Blob(['<svg/>'], { type:'image/svg+xml' })),
  download: vi.fn(),
}))

vi.mock('../api', () => ({ api: { exportBoard: exportMocks.serverExport } }))

vi.mock('./exportDocument', async (original) => ({
  ...await original<typeof import('./exportDocument')>(),
  canvasViewportCapturePdf: exportMocks.pdf,
  canvasCaptureSvg: exportMocks.svg,
  downloadCanvasBlob: exportMocks.download,
}))

import { CanvasExportModal } from './CanvasExportModal'

afterEach(() => { cleanup(); vi.clearAllMocks() })

const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: {}, edges: {}, order: [],
}
const snapshot: BoardSnapshot = {
  board: { id: 'board', project_id: 'project', name: 'Board', camera: board.camera, layers: [], revision: 0 },
  nodes: [], edges: [], timelinePlacements: [], timelines: [], lanes: [], timelineTasks: [], timelineDependencies: [], tasks: [], assignments: [],
}

describe('CanvasExportModal canvas capture', () => {
  it('uses the live canvas renderer for current-view PNG output', async () => {
    const onCaptureViewport = vi.fn(async () => new Blob(['live'], { type:'image/png' }))
    const onSaveSettings = vi.fn()
    render(<CanvasExportModal
      board={board} snapshot={snapshot} camera={board.camera} viewport={{ width: 900, height: 600 }}
      selection={{ nodes: new Set(), edges: new Set() }} projectName="Project" author="Ada"
      initialSettings={{ format: 'png', scope: 'viewport' }} canCreateVersion={false}
      onCreateVersion={vi.fn()} onSaveSettings={onSaveSettings} onCaptureViewport={onCaptureViewport} onClose={vi.fn()}
    />)

    fireEvent.click(screen.getByText('Advanced'))
    expect(screen.getByRole('checkbox', { name: 'Disable edge animation in exported output' })).toBeChecked()
    fireEvent.click(screen.getByRole('button', { name: 'Export PNG' }))

    await waitFor(() => expect(onCaptureViewport).toHaveBeenCalledWith(expect.objectContaining({ format:'png',scope:'viewport',theme:'light' })))
    expect(exportMocks.serverExport).not.toHaveBeenCalled()
    expect(onSaveSettings).toHaveBeenCalledWith(expect.objectContaining({ disableEdgeAnimation: true }))
    expect(exportMocks.download).toHaveBeenCalledWith(expect.any(Blob), expect.stringMatching(/\.png$/))
  })

  it('offers themed output and filename settings without hidden-content or decorative controls', () => {
    const onSaveSettings = vi.fn()
    const onClose = vi.fn()
    render(<CanvasExportModal
      board={board} snapshot={snapshot} camera={board.camera} viewport={{ width: 900, height: 600 }}
      selection={{ nodes: new Set(), edges: new Set() }} projectName="Project" author="Ada"
      initialSettings={{ format: 'png', scope: 'full' }} canCreateVersion={false}
      onCreateVersion={vi.fn()} onSaveSettings={onSaveSettings} onCaptureViewport={vi.fn(async () => new Blob(['live'], {type:'image/png'}))} onClose={onClose}
    />)

    expect(screen.getByRole('option', { name: '8×' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: '10×' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Resolution'), { target: { value: '10' } })
    fireEvent.change(screen.getByLabelText('Export theme'), { target: { value: 'dark' } })
    expect(screen.queryByLabelText('Title')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Include hidden layers')).not.toBeInTheDocument()
    expect(screen.getByText('Hidden objects and hidden layers are excluded. Full canvas includes objects outside your current view.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Filename pattern'), { target: { value: 'Quarterly-operating-model-{date}' } })
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))

    expect(onSaveSettings).toHaveBeenCalledWith(expect.objectContaining({
      theme: 'dark',
      png: expect.objectContaining({ resolution: 10, background: '#0c0b0a' }),
      document: expect.objectContaining({ filename: 'Quarterly-operating-model-{date}' }),
    }))
    expect(onClose).toHaveBeenCalled()
  })

  it('uses print quality by default for canvas PDF exports', async () => {
    render(<CanvasExportModal
      board={board} snapshot={snapshot} camera={board.camera}
      selection={{ nodes: new Set(), edges: new Set() }} projectName="Project" author="Ada"
      initialSettings={{ format: 'pdf', scope: 'full' }} canCreateVersion={false}
      onCreateVersion={vi.fn()} onSaveSettings={vi.fn()} onCaptureViewport={vi.fn(async () => new Blob(['live'], {type:'image/png'}))} onClose={vi.fn()}
    />)

    expect(screen.getByLabelText('PDF quality')).toHaveValue('4')
    fireEvent.click(screen.getByRole('button', { name: 'Export PDF' }))

    await waitFor(() => expect(exportMocks.pdf).toHaveBeenCalledWith(expect.any(Blob), expect.objectContaining({ settings:expect.objectContaining({format:'pdf',pdf:expect.objectContaining({resolution:4})}) })))
    expect(exportMocks.serverExport).not.toHaveBeenCalled()
  })
})


it('downloads VSDX without creating a version when that option is disabled', async () => {
  const onCreateVersion = vi.fn(async () => 'V2')
  render(<CanvasExportModal
    board={board} snapshot={snapshot} camera={board.camera}
    selection={{ nodes: new Set(), edges: new Set() }} projectName="Project" author="Ada"
    initialSettings={{ format: 'vsdx', scope: 'full' }} canCreateVersion={true}
    onCreateVersion={onCreateVersion} onSaveSettings={vi.fn()} onCaptureViewport={vi.fn(async () => new Blob(['live'], {type:'image/png'}))} onClose={vi.fn()}
  />)
  fireEvent.click(screen.getByRole('checkbox', { name: 'Create a project version first' }))
  fireEvent.click(screen.getByRole('button', { name: 'Export VSDX' }))
  await waitFor(() => expect(exportMocks.download).toHaveBeenCalledWith(expect.any(Blob), expect.stringMatching(/\.vsdx$/)))
  expect(onCreateVersion).not.toHaveBeenCalled()
})


it('reveals an offscreen object from the export inventory so it can be selected and deleted', () => {
  const onRevealNode=vi.fn()
  const offscreen={id:'offscreen',board_id:'board',node_type:'rect' as const,x:0,y:-5000,width:150,height:100,style:{},label:{text:'Offscreen rectangle'},layer_index:0,lift:0,parent_node_id:null,locked:false,hidden:false,payload:{},sort_order:0,revision:0}
  render(<CanvasExportModal board={{...board,nodes:{offscreen},order:['offscreen']}} snapshot={snapshot} camera={board.camera} selection={{nodes:new Set(),edges:new Set()}} projectName="Project" author="Ada" initialSettings={{format:'png',scope:'full'}} canCreateVersion={false} onCreateVersion={vi.fn()} onSaveSettings={vi.fn()} onCaptureViewport={vi.fn()} onRevealNode={onRevealNode} onClose={vi.fn()}/>)
  fireEvent.click(screen.getByText('Review canvas objects (1)'))
  fireEvent.click(screen.getByRole('button',{name:'Show rectangle: Offscreen rectangle on canvas'}))
  expect(onRevealNode).toHaveBeenCalledWith('offscreen')
})
