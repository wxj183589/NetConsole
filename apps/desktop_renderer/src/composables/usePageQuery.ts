import { computed, onScopeDispose, shallowRef } from 'vue'

/** Owns one visible read at a time. Keys must include the page's data scope. */
export function usePageQuery<T, Key>(read: (key: Key, signal: AbortSignal) => Promise<T>) {
  const data = shallowRef<T>()
  const error = shallowRef<unknown>()
  const busy = shallowRef(false)
  const initialLoading = computed(() => busy.value && data.value === undefined)
  let current: { key: Key; controller: AbortController; promise: Promise<void> } | undefined

  function cancel(): void {
    current?.controller.abort()
    current = undefined
    busy.value = false
  }

  function reset(): void {
    cancel()
    data.value = undefined
    error.value = undefined
  }

  function load(key: Key): Promise<void> {
    if (current && Object.is(current.key, key)) return current.promise
    cancel()
    const controller = new AbortController()
    const promise = (async () => {
      try {
        // Publish ownership before read runs, including when it throws synchronously.
        await Promise.resolve()
        if (controller.signal.aborted) return
        const result = await read(key, controller.signal)
        if (!controller.signal.aborted) data.value = result
      } catch (cause) {
        if (!controller.signal.aborted) {
          error.value = cause
          controller.abort()
        }
      } finally {
        if (current?.controller === controller) {
          current = undefined
          busy.value = false
        }
      }
    })()
    current = { key, controller, promise }
    error.value = undefined
    busy.value = true
    return promise
  }

  onScopeDispose(cancel)
  return { data, error, busy, initialLoading, load, cancel, reset }
}
