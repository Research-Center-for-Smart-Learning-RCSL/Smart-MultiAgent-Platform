// Stable query-key factory so invalidation from any call-site hits the right
// cache entry. Conventions:
//   ['activities', 'types', projectId]
//   ['activities', 'submissions', chatroomId, sessionId|null]
//   ['activities', 'game', chatroomId]

export const activityKeys = {
  types: (projectId: string) => ['activities', 'types', projectId] as const,
  // Installed platform examples + this project's enabled state. Separate from
  // `types` because opting in changes both, and the import dialog has to be able
  // to refresh its own list without discarding the types table's cache.
  examples: (projectId: string) => ['activities', 'examples', projectId] as const,
  // Process-global first-party validators (GET /api/activity-validators); no
  // project scope — the registry is the same for every project.
  validators: () => ['activities', 'validators'] as const,
  // Platform-wide governance policy (GET /api/activity-policy); no project scope.
  policy: () => ['activities', 'policy'] as const,
  activeActivation: (chatroomId: string) => ['activities', 'activation', chatroomId] as const,
  submissions: (chatroomId: string, sessionId?: string | null) =>
    ['activities', 'submissions', chatroomId, sessionId ?? null] as const,
  // The caller's own view of the room's game: it holds their rack, so it is never
  // shared between viewers and the room id alone is enough of a key.
  game: (chatroomId: string) => ['activities', 'game', chatroomId] as const,
}
