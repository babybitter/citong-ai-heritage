import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', 'CITONG_')
  const target = env.CITONG_API_TARGET || 'http://127.0.0.1:8000'
  const address = new URL(target)
  if (!['http:', 'https:'].includes(address.protocol) || address.username || address.password) {
    throw new Error('CITONG_API_TARGET must be an HTTP(S) origin without embedded credentials')
  }
  return {
    plugins: [
      vue(),
      {
        name: 'citong-development-lab-boundary',
        configurePreviewServer(server) {
          for (const path of ['/component-lab.html', '/src/dev']) {
            server.middlewares.use(path, (_request, response) => {
              response.statusCode = 404
              response.end('Not found')
            })
          }
        },
      },
    ],
    server: { port: 5173, strictPort: true, proxy: { '/api': target } },
  }
})

throw new Error('intentional isolated CI build fault')
