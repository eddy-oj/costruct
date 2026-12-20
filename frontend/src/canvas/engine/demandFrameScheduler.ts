export interface DemandFrame {
  fullRender: boolean
  present: boolean
  now: number
  deltaMs: number
}

type FrameRequest = (callback: FrameRequestCallback) => number
type FrameCancel = (handle: number) => void
type FrameConsumer = (frame: DemandFrame) => boolean

/** Coalesces canvas work and stays alive only while animation is active. */
export class DemandFrameScheduler {
  private handle = 0
  private fullRenderPending = false
  private presentPending = false
  private previousFrameAt: number | null = null
  private disposed = false

  constructor(
    private readonly consume: FrameConsumer,
    private readonly requestFrame: FrameRequest = (callback) => requestAnimationFrame(callback),
    private readonly cancelFrame: FrameCancel = (handle) => cancelAnimationFrame(handle),
  ) {}

  requestFullRender() {
    if (this.disposed) return
    this.fullRenderPending = true
    this.schedule()
  }

  requestPresent() {
    if (this.disposed) return
    this.presentPending = true
    this.schedule()
  }

  destroy() {
    this.disposed = true
    this.fullRenderPending = false
    this.presentPending = false
    this.previousFrameAt = null
    if (this.handle) this.cancelFrame(this.handle)
    this.handle = 0
  }

  private schedule() {
    if (this.handle || this.disposed) return
    this.handle = this.requestFrame(this.run)
  }

  private readonly run = (now: number) => {
    this.handle = 0
    if (this.disposed) return
    const fullRender = this.fullRenderPending
    const present = this.presentPending
    this.fullRenderPending = false
    this.presentPending = false
    const deltaMs = this.previousFrameAt == null
      ? 0
      : Math.min(100, Math.max(0, now - this.previousFrameAt))
    const keepAlive = this.consume({ fullRender, present, now, deltaMs })
    this.previousFrameAt = keepAlive ? now : null
    if (keepAlive || this.fullRenderPending || this.presentPending) this.schedule()
  }
}
