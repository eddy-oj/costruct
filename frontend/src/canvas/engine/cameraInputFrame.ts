/** Coalesces any number of raw camera events into one update per display frame. */
export class CameraInputFrame {
  private frame: number | null = null

  constructor(private readonly apply: () => void) {}

  schedule() {
    if (this.frame !== null) return
    this.frame = window.requestAnimationFrame(() => {
      this.frame = null
      this.apply()
    })
  }

  destroy() {
    if (this.frame !== null) window.cancelAnimationFrame(this.frame)
    this.frame = null
  }
}
