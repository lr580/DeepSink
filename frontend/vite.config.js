import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发模式把接口、资料文件和看板自带文档一起转发给本地 board 后端，保持与构建产物一致的 /api、/files、/docs 路径；Host 改为后端地址以通过只监听本机的校验。
export default defineConfig({ plugins: [vue()], server: { host: '127.0.0.1', port: 5173, strictPort: true, proxy: { '/api': { target: 'http://127.0.0.1:8765', changeOrigin: true }, '/files': { target: 'http://127.0.0.1:8765', changeOrigin: true }, '/docs': { target: 'http://127.0.0.1:8765', changeOrigin: true } } } })
