import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 开发代理的后端地址可配置：默认仍指向 B02 的 7100，旧启动方式不变。
// 使用 7101 等端口时只需设置 WORKBENCH_API_PORT=7101，三处代理同时生效。
const backendHost = process.env.WORKBENCH_API_HOST || '127.0.0.1'
const backendPort = Number(process.env.WORKBENCH_API_PORT || 7100)
const apiTarget = `http://${backendHost}:${backendPort}`
const wsTarget = `ws://${backendHost}:${backendPort}`
const devPort = Number(process.env.WORKBENCH_DEV_PORT || 5173)

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: devPort,
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: true,
      },
      '/preview': {
        target: apiTarget,
        changeOrigin: true,
      },
      '/history-archives': {
        target: apiTarget,
        changeOrigin: true,
      },
      '/ws': {
        target: wsTarget,
        ws: true,
      },
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules/@xyflow/')) return 'flow-canvas'
          if (id.includes('node_modules/@dagrejs/')) return 'graph-layout'
          if (id.includes('node_modules/react')) return 'react-vendor'
          return undefined
        },
      },
    },
  },
})
