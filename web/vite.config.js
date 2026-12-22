import react from '@vitejs/plugin-react'

const api = { '/api': 'http://127.0.0.1:8102' }
export default {
  plugins: [react()],
  server: { host: '127.0.0.1', port: 3102, strictPort: true, proxy: api },
  preview: { host: '127.0.0.1', port: 3102, strictPort: true, proxy: api },
}
