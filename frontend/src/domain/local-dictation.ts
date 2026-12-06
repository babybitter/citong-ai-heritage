type RecognitionResult = { isFinal: boolean; 0: { transcript: string } }
type Recognition = {
  processLocally: boolean
  lang: string
  continuous: boolean
  interimResults: boolean
  onresult: ((e: { results: ArrayLike<RecognitionResult> }) => void) | null
  onerror: (() => void) | null
  onend: (() => void) | null
  start(track: MediaStreamTrack): void
  stop(): void
  abort(): void
}
type LocalEngine = {
  new (): Recognition
  available?: (options: { langs: string[]; processLocally: true }) => Promise<string>
}
export function localEngine(browser: Window): LocalEngine | undefined {
  return (browser as Window & { SpeechRecognition?: LocalEngine }).SpeechRecognition
}
export async function prepareDictation(engine: LocalEngine | undefined, consent: string) {
  if (!consent.trim()) throw new Error('请先填写本次录音许可记录。')
  if (
    !engine?.available ||
    (await engine.available({ langs: ['zh-CN'], processLocally: true })) !== 'available'
  )
    throw new Error('本机没有可用的中文听写服务，可以直接填写观察文字。')
  const recognizer = new engine()
  if (!('processLocally' in recognizer)) throw new Error('当前浏览器无法启用本机听写。')
  recognizer.processLocally = true
  recognizer.lang = 'zh-CN'
  recognizer.continuous = true
  recognizer.interimResults = false
  return recognizer
}
