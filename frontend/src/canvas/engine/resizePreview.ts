export const fixedPreviewTextTransform = (containerScaleX: number, offsetX: number) => {
  const safeScale = Math.max(0.001, containerScaleX)
  return { scaleX: 1 / safeScale, x: offsetX / safeScale }
}
