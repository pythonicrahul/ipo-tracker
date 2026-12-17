// Alerts sent before the app moved, and the installed phone app, open "/": pass those on to the app.
// Everyone else sees this page, signed in or not.
if (location.hash.startsWith('#/') || matchMedia('(display-mode: standalone)').matches || navigator.standalone) {
  location.replace('/app/' + location.hash)
} else {
  addEventListener('DOMContentLoaded', () => fetch('/api/session').then(r => r.json()).then(s => {
    if (s.signed_in) document.querySelectorAll('a[href="/app/"]').forEach(a => { a.textContent = 'Open app' })
  }).catch(() => {}))
}
