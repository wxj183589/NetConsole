import { onScopeDispose, ref, shallowRef } from 'vue'

export function usePageLoad<T>(isEmpty: (data: T) => boolean) {
  const data = shallowRef<T>()
  const state = ref<'IDLE' | 'LOADING' | 'SUCCESS' | 'EMPTY' | 'ERROR' | 'REFRESHING'>('IDLE')
  const showSkeleton = ref(false)
  const error = shallowRef<unknown>()
  let timer: ReturnType<typeof setTimeout> | undefined
  let pending: { key: string; promise: Promise<void>; controller: AbortController } | undefined
  let generation = 0

  function clear(): void {
    generation++
    pending?.controller.abort()
    pending = undefined
    clearTimeout(timer)
    showSkeleton.value = false
    data.value = undefined
    error.value = undefined
    state.value = 'IDLE'
  }

  function load(key: string, request: (signal: AbortSignal) => Promise<T>): Promise<void> {
    if (pending?.key === key) return pending.promise
    pending?.controller.abort()
    const controller = new AbortController()
    const current = ++generation
    error.value = undefined
    state.value = data.value === undefined ? 'LOADING' : 'REFRESHING'
    clearTimeout(timer)
    if (state.value === 'LOADING') timer = setTimeout(() => { showSkeleton.value = true }, 180)
    const promise = Promise.resolve().then(() => {
      controller.signal.throwIfAborted()
      return request(controller.signal)
    }).then((value) => {
      if (current !== generation) return
      data.value = value
      state.value = isEmpty(value) ? 'EMPTY' : 'SUCCESS'
    }).catch((cause: unknown) => {
      if (current !== generation) return
      error.value = cause
      state.value = 'ERROR'
    }).finally(() => {
      if (current !== generation) return
      pending = undefined
      clearTimeout(timer)
      showSkeleton.value = false
    })
    pending = { key, promise, controller }
    return promise
  }

  onScopeDispose(clear)
  return { data, state, error, showSkeleton, load, clear }
}
