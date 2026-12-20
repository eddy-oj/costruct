import { assertAuthSession, authSessionRevision } from './authSession'

/** Keep delayed callbacks and multi-request saves with their initiating user. */
export function apiForAuthSession<T extends Record<string, (...args: never[]) => Promise<unknown>>>(
  api: T, session = authSessionRevision(), beforeCall: () => void = () => undefined,
): T {
  return new Proxy(api, {
    get(target, key, receiver) {
      const method = Reflect.get(target, key, receiver)
      if (typeof method !== 'function' || !Object.hasOwn(target, key)) return method
      return async (...args: unknown[]) => {
        assertAuthSession(session)
        beforeCall()
        try {
          const result = await Reflect.apply(method, target, args)
          assertAuthSession(session)
          return result
        } catch (error) {
          assertAuthSession(session)
          throw error
        }
      }
    },
  })
}
