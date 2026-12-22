import { ipcRenderer } from 'electron'

// This isolated preload belongs only to the fixed, script-free credential
// dialog. Nothing is exposed to the page's main world or product renderer.
window.addEventListener('DOMContentLoaded', () => {
  const form = document.querySelector<HTMLFormElement>('#credential')
  const username = document.querySelector<HTMLInputElement>('#username')
  const password = document.querySelector<HTMLInputElement>('#password')
  const port = document.querySelector<HTMLInputElement>('#port')
  if (!form || !username || !password || !port) return
  form.addEventListener('submit', event => {
    event.preventDefault()
    if (!event.isTrusted || !form.reportValidity()) return
    const credentials = { username: username.value, password: password.value, port: Number(port.value) }
    username.value = ''
    password.value = ''
    form.querySelector('button')!.disabled = true
    void ipcRenderer.invoke('netconsole:v2-fit-ap:credential', credentials).catch(() => undefined)
    credentials.password = ''
    credentials.username = ''
  }, { once: true })
})
