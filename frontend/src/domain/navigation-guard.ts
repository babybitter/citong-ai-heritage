let currentGuard: {
  allowNavigation: () => boolean
  needsUnloadPrompt: () => boolean
} | null = null
export function registerNavigationGuard(
  allowNavigation: () => boolean,
  needsUnloadPrompt = () => false,
) {
  const guard = { allowNavigation, needsUnloadPrompt }
  currentGuard = guard
  return () => {
    if (currentGuard === guard) currentGuard = null
  }
}
export function allowWorkspaceNavigation() {
  return currentGuard?.allowNavigation() ?? true
}
export function activeViewNeedsUnloadPrompt() {
  return currentGuard?.needsUnloadPrompt() ?? false
}
