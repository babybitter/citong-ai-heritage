import { ApiFailure, UUID } from './transport.ts'
export function invalid(): never {
  throw new ApiFailure(0, 'invalid-response')
}
export function record(value: unknown, fields: readonly string[]): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return invalid()
  const result = value as Record<string, unknown>
  if (
    Object.keys(result).length !== fields.length ||
    fields.some((key) => !Object.hasOwn(result, key))
  )
    return invalid()
  return result
}
export function text(value: unknown, max = 2000): string {
  return typeof value === 'string' && value.trim().length > 0 && value.length <= max
    ? value
    : invalid()
}
export function id(value: unknown): string {
  const result = text(value, 36)
  return UUID.test(result) ? result.toLowerCase() : invalid()
}
export function choice<T extends string>(value: unknown, allowed: readonly T[]): T {
  return typeof value === 'string' && allowed.includes(value as T) ? (value as T) : invalid()
}
export function postHeaders(csrf: string, key: string) {
  if (!/^[A-Za-z0-9_-]{43}$/.test(csrf) || !/^[A-Za-z0-9_-]{16,128}$/.test(key)) return invalid()
  return { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, 'Idempotency-Key': key }
}
