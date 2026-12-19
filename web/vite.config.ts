import { defineConfig, loadEnv, type ProxyOptions } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', 'DESKSTAFF_')
  const port = env.DESKSTAFF_PORT || '8788'
  if (!/^\d{1,5}$/.test(port)) throw new Error('Invalid Deskstaff port')
  const backend = 'http://127.0.0.1:' + port
  const proxy: Record<string, ProxyOptions> = {
    '/api/permissions': { target: 'http://127.0.0.1:8000', changeOrigin: true },
    '/api/': { target: backend, changeOrigin: true, timeout: 120000 },
    '/ws/perception': {
      target: 'ws://127.0.0.1:8765',
      changeOrigin: true,
      ws: true,
      rewrite: () => '/ws',
      configure(server) {
        server.on('proxyReqWs', (out, req, socket) => {
          const host = req.headers.host || ''
          if (!/^(127\.0\.0\.1|localhost):\d+$/.test(host) || req.headers.origin !== 'http://' + host) {
            socket.destroy()
            out.destroy()
            return
          }
          out.setHeader('Origin', 'http://127.0.0.1:8765')
        })
      },
    },
  }
  const options = { host: '127.0.0.1', port: 5173, strictPort: true, proxy }
  return {
    plugins: [react()], server: options, preview: options,
    define: { 'import.meta.env.VITE_CHIEF_URL': JSON.stringify(backend + '/chief') },
    build: {rollupOptions: {output: {manualChunks: {
      react: ['react', 'react-dom'], motion: ['framer-motion'],
    }}}},
  }
})
