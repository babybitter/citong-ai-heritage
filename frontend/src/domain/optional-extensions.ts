export function enabledExtensions(values: Record<string, unknown> = {}) {
  const enabled = (key: string) =>
    values[key] === undefined ? values.PROD !== true : values[key] === 'true'
  return {
    spatial: enabled('VITE_CITONG_SPATIAL_ENABLED'),
    dictation: enabled('VITE_CITONG_ASR_ENABLED'),
    video: enabled('VITE_CITONG_VIDEO_ENABLED'),
  }
}
export const extensions = enabledExtensions(import.meta.env)
