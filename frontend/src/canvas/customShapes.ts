export interface CustomShape {
  key: string
  label: string
  category: string
  description: string
  src: string
  width: number
  height: number
  sourceUrl: string
}

/** Product-neutral custom artwork can be registered here without changing the insert flow. */
export const CUSTOM_SHAPES: CustomShape[] = []
