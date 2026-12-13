import { defineConfig } from 'vite'

export default defineConfig({
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/path': {
        target: 'http://127.0.0.1:8000',
        timeout: 0,
        proxyTimeout: 0,
      },
    },
  },
})
