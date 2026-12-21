import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // Pinned to 127.0.0.1, not 'localhost': the Django session cookie is
  // host-only and SameSite=Lax (webapp/cmweb/settings/dev.py), so the
  // frontend must be *served* from the same host the API/cookie use or the
  // browser drops the cookie on cross-site fetches, even with
  // credentials: "include".
  server: {
    host: '127.0.0.1',
    // The watcher is the one piece of the dev loop that fails silently: when
    // the host runs out of inotify watches, edits simply never reach the
    // browser. /etc/sysctl.d/99-content-machine-inotify.conf raises the
    // kernel budget on this VPS; CM_VITE_POLL=1 is the escape hatch for a
    // host where that is not possible (a container without CAP_SYS_ADMIN, a
    // network mount that emits no inotify events at all).
    watch: process.env.CM_VITE_POLL === '1'
      ? { usePolling: true, interval: 400 }
      : undefined,
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/setupTests.ts'],
  },
})
